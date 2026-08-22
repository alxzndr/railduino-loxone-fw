# Home Assistant integration

Turns the modules' UDP stream into proper Home Assistant devices - one device per
module, with **24 input binary sensors, 12 commandable relay switches** and
diagnostic sensors - plus a package of alert automations.

Entirely optional. The firmware works fine without any of this.

```
                                     +--> InfluxDB (optional, see ../grafana)
Railduino ---UDP---> collector add-on |
     ^                               +--> MQTT discovery --> Home Assistant
     +-------- relay commands --------+
```

## What you need

- Home Assistant OS or Supervised (this is a **local add-on**, so it needs the
  Supervisor; a bare Docker/Core install can run `railduino_collector/collector.py`
  directly instead, with `/data/options.json` written by hand)
- The **Mosquitto broker** add-on and the MQTT integration
- An InfluxDB to write to - the InfluxDB add-on is fine. If you only want the HA
  entities and no history, point `influx_url` anywhere and ignore the write
  errors, or strip the InfluxDB calls from `collector.py`

## Install

1. Copy the add-on to the Supervisor's local add-on directory:

   ```sh
   scp -r railduino_collector root@homeassistant.local:/addons/
   ```

2. Settings -> Add-ons -> Add-on Store -> the three-dot menu -> **Check for updates**, then install
   **Railduino Collector**.

3. In the add-on's Configuration tab, set:

   | Option | Meaning |
   |---|---|
   | `influx_url`, `influx_database`, `influx_username`, `influx_password` | where to write history |
   | `listen_port` | UDP port to listen on (default 55555) |
   | `home_assistant` | `true` to publish MQTT discovery |
   | `device_ip_base` | first three octets of the module subnet, e.g. `192.168.1.` |
   | `device_command_port` | module command port (default 44444) |

   The MQTT broker address and credentials are **not** configured here - the
   Supervisor hands them over automatically via the `mqtt:need` service.

4. Start it. The log should show `[mqtt] connected`, `[mqtt] announced railN`,
   and after ~25 s a line reporting how many entities Home Assistant registered.

5. If the modules are on a different subnet than Home Assistant, broadcasts won't
   reach it - point each module's unicast mirror at the collector host:

   ```sh
   python3 ../../tools/send_command.py rail1 "mirror <collector-host-ip>"
   ```

   Or compile the address in via `COLLECTOR_IP` / `COLLECTOR_ENABLED` in
   `config.h`, so a freshly flashed module reports with no manual step.

## Entities

| Per device | |
|---|---|
| 24 x `binary_sensor` | `Input 1` ... `Input 24` |
| 12 x `switch` | `Relay 1` ... `Relay 12`, commandable |
| diagnostic `sensor`s | uptime, free memory, send failures, Ethernet resets, input events, last boot cause, IP address, address mode |

The relay switches are **not optimistic**. A command from HA becomes a
`railN doX on` UDP packet, and the entity only changes when the module reports
its own relay state back - so what you see is what the hardware did. That
reporting requires firmware **v1.3.0 or newer**; on older builds the switches
accept commands but their state stays unknown.

Entities go unavailable if the module stops sending heartbeats **or** if the
collector dies (via its MQTT last will), so a stale value is never shown as
current.

## Alerts

`railduino.yaml` is a Home Assistant package. **Edit
`notify.YOUR_NOTIFY_SERVICE` first**, then:

```sh
scp railduino.yaml root@homeassistant.local:/config/packages/railduino.yaml
```

It needs `homeassistant: packages: !include_dir_named packages` in your
`configuration.yaml`, and a **full restart** - packages are only read at startup.

| Automation | Fires when |
|---|---|
| Railduino - module offline | a module's entities unavailable for 2 min |
| Railduino - module recovered | all modules back online |
| Railduino - watchdog reboot | a boot event with cause `W` |
| Railduino - collector offline | the collector has been down 5 min |

Two details make these trustworthy rather than noisy. The offline alert counts
unavailable modules by scanning the entity list, so modules you haven't flashed
yet are never reported as missing, and its two-minute grace period means a Home
Assistant restart doesn't cry wolf. The watchdog alert listens on a deliberately
**non-retained** MQTT topic - a retained one would replay old boot events as
fresh alarms on every restart.

## Topics

| Topic | |
|---|---|
| `railduino/<dev>/di/<n>/state` | `ON` / `OFF`, retained |
| `railduino/<dev>/relay/<n>/state` | `ON` / `OFF`, retained |
| `railduino/<dev>/relay/<n>/set` | command in |
| `railduino/<dev>/stat/<field>` | diagnostics, retained |
| `railduino/<dev>/status` | `online` / `offline`, retained |
| `railduino/<dev>/event/boot` | boot event, **not** retained |
| `railduino/collector/status` | collector liveness (MQTT last will) |

## Updating the add-on

Local add-ons need a three-step dance, and the last step branches:

1. `scp` the files to `/addons/railduino_collector/`
2. `POST /store/reload`
3. `POST /store/addons/local_railduino_collector/update` if you bumped `version:`
   in `config.yaml`, or `.../rebuild` if you didn't

Getting those two the wrong way round gives `app_rebuild_version_changed_error`,
which does not explain itself. Also note the Supervisor **replaces** the options
object wholesale on a POST, so send every key.
