#!/usr/bin/env python3
"""Railduino UDP telemetry -> InfluxDB + Home Assistant (MQTT discovery).

Listens for the text packets railduino-switch-fw broadcasts/mirrors:
    rail1 di13 1                                    input state change / refresh
    rail1 relays 001000000000                       relay bitmap
    rail1 alive 3600                                10s heartbeat, uptime seconds
    rail1 stats up=60 tx=151 txf=0 ev=0 rx=1 rst=0 ram=7289
    rail1 boot 1.4.0 cause=W ip=192.168.1.101 net=dhcp  boot announcement

and does two things with them:

InfluxDB 1.x line protocol (all numeric fields float - InfluxDB rejects a field
that flips int<->float), for the Grafana dashboard and its alert rules.

MQTT discovery, so every device appears in Home Assistant as a proper device
with 24 binary sensors, 12 switches and diagnostic sensors. Relay switches are
commandable: an HA command is translated back into a "railN doX on" UDP packet
to the device, which then reports its real relay state - the entities are never
optimistic.

Entities go unavailable if either the device stops sending heartbeats or this
collector dies (MQTT last will), so HA never shows stale state as if it were
current.
"""
import base64
import json
import os
import re
import socket
import threading
import time
import urllib.error
import urllib.request

OPTIONS_FILE = "/data/options.json"
SUPERVISOR = "http://supervisor"

FLUSH_SECONDS = 5.0
FLUSH_LINES = 100
BUFFER_CAP = 5000            # keep at most this many pending lines if InfluxDB is down
DEDUPE_WINDOW = 0.2          # firmware sends every event twice ~1ms apart
ERROR_LOG_INTERVAL = 60.0
OFFLINE_AFTER = 60.0         # heartbeat is every 10s; 6 missed = offline
DISCOVERY_PREFIX = "homeassistant"
TOPIC_ROOT = "railduino"

NUM_INPUTS = 24
NUM_RELAYS = 12

MSG_RE = re.compile(r"^rail(\d+)\s+(\S+)(?:\s+(.*))?$")
DI_RE = re.compile(r"^di(\d+)$")

STAT_SENSORS = {
    # field: (name, unit, device_class, state_class, icon)
    "up": ("Uptime", "s", "duration", "total_increasing", None),
    "ram": ("Free memory", "B", "data_size", "measurement", "mdi:memory"),
    "txf": ("Send failures", None, None, "total_increasing", "mdi:alert-circle-outline"),
    "rst": ("Ethernet resets", None, None, "total_increasing", "mdi:restart-alert"),
    "ev": ("Input events", None, None, "total_increasing", "mdi:gesture-tap-button"),
}


def load_options():
    with open(OPTIONS_FILE) as f:
        return json.load(f)


def supervisor_get(path):
    token = os.environ.get("SUPERVISOR_TOKEN")
    req = urllib.request.Request(f"{SUPERVISOR}{path}")
    req.add_header("Authorization", f"Bearer {token}")
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.loads(r.read())["data"]


# ---------------------------------------------------------------------------
# Parsing
# ---------------------------------------------------------------------------
def parse(text):
    """Parse one packet into (device, kind, payload) or None."""
    m = MSG_RE.match(text.strip())
    if not m:
        return None
    return "rail" + m.group(1), m.group(2), (m.group(3) or "").strip()


def parse_boot(rest):
    """Boot payload -> dict. Older firmware sends only a version and cause."""
    out = {"version": "?", "cause": "?", "ip": "?", "net": "?"}
    for part in rest.split():
        key, sep, value = part.partition("=")
        if sep:
            if key in out:
                out[key] = value or "?"
        else:
            out["version"] = part
    return out


def to_line(device, kind, rest, ns):
    """InfluxDB line protocol for one packet, or None if it isn't a metric."""
    dm = DI_RE.match(kind)
    if dm and rest in ("0", "1"):
        return f"input,device={device},channel={int(dm.group(1)):02d} value={float(rest)} {ns}"

    if kind == "relays":
        return "\n".join(
            f"relay,device={device},channel={i:02d} value={1.0 if ch == '1' else 0.0} {ns}"
            for i, ch in enumerate(rest[:NUM_RELAYS], start=1))

    if kind == "alive" and rest.isdigit():
        return f"alive,device={device} uptime={float(rest)} {ns}"

    if kind == "stats":
        fields = []
        for part in rest.split():
            k, _, v = part.partition("=")
            try:
                fields.append(f"{k}={float(v)}")
            except ValueError:
                pass
        return f"stats,device={device} {','.join(fields)} {ns}" if fields else None

    if kind == "boot":
        fields = parse_boot(rest)
        return (f'boot,device={device},cause={fields["cause"]},net={fields["net"]} '
                f'value=1.0,version="{fields["version"]}",ip="{fields["ip"]}" {ns}')

    return None


# ---------------------------------------------------------------------------
# Home Assistant bridge
# ---------------------------------------------------------------------------
class HomeAssistantBridge:
    def __init__(self, mqtt_conf, ip_base, send_udp):
        import paho.mqtt.client as mqtt          # imported here so Influx-only still runs

        self.send_udp = send_udp
        self.ip_base = ip_base
        self.announced = set()
        self.online = {}                          # device -> bool
        self.versions = {}                        # device -> firmware version

        self.client = mqtt.Client(
            mqtt.CallbackAPIVersion.VERSION2, client_id="railduino_collector")
        if mqtt_conf.get("username"):
            self.client.username_pw_set(mqtt_conf["username"], mqtt_conf.get("password"))
        # If this collector dies, every entity it publishes goes unavailable
        # rather than freezing at its last value.
        self.client.will_set(f"{TOPIC_ROOT}/collector/status", "offline", retain=True)
        self.client.on_connect = self._on_connect
        self.client.on_message = self._on_message
        self.client.connect(mqtt_conf["host"], int(mqtt_conf["port"]), keepalive=30)
        self.client.loop_start()

    def _on_connect(self, client, userdata, flags, reason_code, properties=None):
        print(f"[mqtt] connected ({reason_code})")
        client.publish(f"{TOPIC_ROOT}/collector/status", "online", retain=True)
        client.subscribe(f"{TOPIC_ROOT}/+/relay/+/set")
        for device in list(self.announced):       # re-announce after a broker restart
            self.announced.discard(device)
            self.announce(device)

    def _on_message(self, client, userdata, msg):
        parts = msg.topic.split("/")              # railduino/rail1/relay/3/set
        if len(parts) != 5:
            return
        device, num = parts[1], parts[3]
        want = msg.payload.decode().strip().upper()
        if want not in ("ON", "OFF") or not num.isdigit():
            return
        # Command the device; its own relay report is what updates the entity.
        self.send_udp(device, f"do{num} {'on' if want == 'ON' else 'off'}")

    # -- discovery ----------------------------------------------------------
    def _device_block(self, device):
        return {
            "identifiers": [f"railduino_{device}"],
            "name": f"Railduino {device}",
            "manufacturer": "Sedtronic",
            "model": "Railduino 1.3",
            "sw_version": self.versions.get(device, "railduino-switch-fw"),
        }

    def _availability(self, device):
        # Both the device AND the collector must be alive for a value to be real.
        return {
            "availability": [
                {"topic": f"{TOPIC_ROOT}/{device}/status"},
                {"topic": f"{TOPIC_ROOT}/collector/status"},
            ],
            "availability_mode": "all",
        }

    def announce(self, device):
        if device in self.announced:
            return
        self.announced.add(device)
        dev = self._device_block(device)
        avail = self._availability(device)

        for i in range(1, NUM_INPUTS + 1):
            self._publish_config("binary_sensor", f"{device}_di{i}", {
                "name": f"Input {i}",
                "unique_id": f"railduino_{device}_di{i}",
                "state_topic": f"{TOPIC_ROOT}/{device}/di/{i}/state",
                "payload_on": "ON", "payload_off": "OFF",
                "icon": "mdi:light-switch",
                "device": dev, **avail,
            })

        for i in range(1, NUM_RELAYS + 1):
            self._publish_config("switch", f"{device}_relay{i}", {
                "name": f"Relay {i}",
                "unique_id": f"railduino_{device}_relay{i}",
                "state_topic": f"{TOPIC_ROOT}/{device}/relay/{i}/state",
                "command_topic": f"{TOPIC_ROOT}/{device}/relay/{i}/set",
                "payload_on": "ON", "payload_off": "OFF",
                "device": dev, **avail,
            })

        for field, (label, unit, dev_class, state_class, icon) in STAT_SENSORS.items():
            cfg = {
                "name": label,
                "unique_id": f"railduino_{device}_{field}",
                "state_topic": f"{TOPIC_ROOT}/{device}/stat/{field}",
                "entity_category": "diagnostic",
                "device": dev, **avail,
            }
            if unit:
                cfg["unit_of_measurement"] = unit
            if dev_class:
                cfg["device_class"] = dev_class
            if state_class:
                cfg["state_class"] = state_class
            if icon:
                cfg["icon"] = icon
            self._publish_config("sensor", f"{device}_{field}", cfg)

        for key, label, icon in (("boot_cause", "Last boot cause", "mdi:restart"),
                                 ("ip", "IP address", "mdi:ip-network"),
                                 ("net", "Address mode", "mdi:ip-network-outline")):
            self._publish_config("sensor", f"{device}_{key}", {
                "name": label,
                "unique_id": f"railduino_{device}_{key}",
                "state_topic": f"{TOPIC_ROOT}/{device}/stat/{key}",
                "entity_category": "diagnostic",
                "icon": icon,
                "device": dev, **avail,
            })
        print(f"[mqtt] announced {device}")

    def _publish_config(self, component, object_id, config):
        self.client.publish(
            f"{DISCOVERY_PREFIX}/{component}/railduino/{object_id}/config",
            json.dumps(config), retain=True)

    # -- state --------------------------------------------------------------
    def set_online(self, device, online):
        if self.online.get(device) is online:
            return
        self.online[device] = online
        self.client.publish(f"{TOPIC_ROOT}/{device}/status",
                            "online" if online else "offline", retain=True)
        print(f"[mqtt] {device} {'online' if online else 'OFFLINE'}")

    def publish(self, device, kind, rest):
        dm = DI_RE.match(kind)
        if dm and rest in ("0", "1"):
            self.client.publish(f"{TOPIC_ROOT}/{device}/di/{dm.group(1)}/state",
                                "ON" if rest == "1" else "OFF", retain=True)
        elif kind == "relays":
            for i, ch in enumerate(rest[:NUM_RELAYS], start=1):
                self.client.publish(f"{TOPIC_ROOT}/{device}/relay/{i}/state",
                                    "ON" if ch == "1" else "OFF", retain=True)
        elif kind == "stats":
            for part in rest.split():
                k, _, v = part.partition("=")
                if k in STAT_SENSORS:
                    self.client.publish(f"{TOPIC_ROOT}/{device}/stat/{k}", v, retain=True)
        elif kind == "boot":
            info = parse_boot(rest)
            if info["version"] != "?":
                self.versions[device] = info["version"]
            self.client.publish(f"{TOPIC_ROOT}/{device}/stat/boot_cause",
                                info["cause"], retain=True)
            if info["ip"] != "?":
                # Worth surfacing because with DHCP (DIP 1) the address can change,
                # and Loxone addresses the module by IP for relay commands.
                self.client.publish(f"{TOPIC_ROOT}/{device}/stat/ip",
                                    info["ip"], retain=True)
            if info["net"] != "?":
                self.client.publish(f"{TOPIC_ROOT}/{device}/stat/net",
                                    info["net"], retain=True)
            # Deliberately NOT retained: a retained boot event would be replayed
            # to Home Assistant on every restart and re-fire the alert.
            self.client.publish(f"{TOPIC_ROOT}/{device}/event/boot",
                                json.dumps({"device": device, "cause": info["cause"],
                                            "version": info["version"],
                                            "ip": info["ip"], "net": info["net"]}),
                                retain=False)


def log_entity_count(delay):
    """Report how many entities HA registered for us. A discovery payload HA
    rejects fails silently otherwise: the add-on looks healthy and the entities
    simply never appear."""
    def run():
        time.sleep(delay)
        try:
            token = os.environ.get("SUPERVISOR_TOKEN")
            req = urllib.request.Request(f"{SUPERVISOR}/core/api/states")
            req.add_header("Authorization", f"Bearer {token}")
            with urllib.request.urlopen(req, timeout=15) as r:
                states = json.loads(r.read())
            mine = [e["entity_id"] for e in states
                    if e["entity_id"].split(".", 1)[-1].startswith("railduino_")
                    or "railduino" in e.get("attributes", {}).get("friendly_name", "").lower()]
            if mine:
                print(f"[ha] {len(mine)} entities registered, e.g. {', '.join(sorted(mine)[:3])}")
            else:
                print("[ha] WARNING: no entities registered - check the MQTT integration")
        except Exception as e:
            print(f"[ha] entity check skipped: {e}")
    threading.Thread(target=run, daemon=True).start()


# ---------------------------------------------------------------------------
def main():
    opts = load_options()
    influx_url = opts["influx_url"].rstrip("/")
    db = opts["influx_database"]
    user = opts["influx_username"]
    password = opts["influx_password"]
    port = int(opts.get("listen_port", 55555))
    ip_base = opts.get("device_ip_base", "192.168.1.")
    device_port = int(opts.get("device_command_port", 44444))
    ha_enabled = bool(opts.get("home_assistant", True))

    if not password:
        raise SystemExit("[collector] influx_password is empty - set it in the add-on configuration.")

    write_url = f"{influx_url}/write?db={db}&precision=ns"
    auth = base64.b64encode(f"{user}:{password}".encode()).decode()

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind(("0.0.0.0", port))
    sock.settimeout(1.0)
    print(f"[collector] listening :{port}/udp -> {influx_url}/{db}")

    tx_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)

    def send_udp(device, command):
        """Send 'railN <command>' back to the device."""
        try:
            n = int(device[4:])
        except ValueError:
            return
        ip = f"{ip_base}{10 + n}"
        tx_sock.sendto(f"{device} {command}".encode(), (ip, device_port))
        print(f"[cmd] {ip} <- {device} {command}")

    ha = None
    if ha_enabled:
        try:
            conf = supervisor_get("/services/mqtt")
            ha = HomeAssistantBridge(conf, ip_base, send_udp)
            log_entity_count(delay=25)
        except Exception as e:
            print(f"[mqtt] disabled - could not start bridge: {e}")

    buffer = []
    last_flush = time.time()
    last_error_log = 0.0
    last_seen = {}
    last_heard = {}              # device -> monotonic of last packet
    stat_rx = stat_written = stat_dropped = stat_badparse = 0

    def flush():
        nonlocal buffer, last_flush, last_error_log, stat_written, stat_dropped
        last_flush = time.time()
        if not buffer:
            return
        body = "\n".join(buffer).encode()
        req = urllib.request.Request(write_url, data=body, method="POST")
        req.add_header("Authorization", f"Basic {auth}")
        try:
            with urllib.request.urlopen(req, timeout=10):
                pass
            stat_written += len(buffer)
            buffer = []
        except (urllib.error.URLError, OSError) as e:
            now = time.time()
            if now - last_error_log > ERROR_LOG_INTERVAL:
                last_error_log = now
                print(f"[collector] influx write failed ({e}); {len(buffer)} lines pending")
            if len(buffer) > BUFFER_CAP:
                stat_dropped += len(buffer) - BUFFER_CAP
                buffer = buffer[-BUFFER_CAP:]

    last_report = time.time()
    while True:
        try:
            data, addr = sock.recvfrom(2048)
            stat_rx += 1
            text = data.decode("ascii", errors="replace")
            mono = time.monotonic()

            parsed = parse(text)
            if parsed is None:
                stat_badparse += 1
                continue
            device, kind, rest = parsed
            last_heard[device] = mono

            if ha:
                ha.announce(device)
                ha.set_online(device, True)

            # The firmware sends real state changes twice and refresh states
            # once, so a duplicate inside the window marks a genuine event.
            key = (addr[0], text)
            prev = last_seen.get(key)
            if prev is not None and mono - prev < DEDUPE_WINDOW:
                line = to_line(device, kind, rest, time.time_ns())
                if line and line.startswith("input,"):
                    buffer.append("event," + line[len("input,"):])
                continue
            last_seen[key] = mono
            if len(last_seen) > 2000:
                cutoff = mono - 5.0
                last_seen = {k: v for k, v in last_seen.items() if v > cutoff}

            if ha:
                ha.publish(device, kind, rest)

            line = to_line(device, kind, rest, time.time_ns())
            if line is None:
                stat_badparse += 1
            else:
                buffer.append(line)
        except TimeoutError:          # socket.timeout is an alias of this since 3.10
            pass

        now = time.time()
        mono = time.monotonic()

        if ha:
            for device, heard in last_heard.items():
                ha.set_online(device, mono - heard < OFFLINE_AFTER)

        if len(buffer) >= FLUSH_LINES or (buffer and now - last_flush >= FLUSH_SECONDS):
            flush()
        if now - last_report >= 300:
            last_report = now
            print(f"[collector] rx={stat_rx} written={stat_written} "
                  f"dropped={stat_dropped} unparsed={stat_badparse} pending={len(buffer)}")


if __name__ == "__main__":
    main()
