# railduino-switch-fw

[![CI](https://github.com/alxzndr/railduino-loxone-fw/actions/workflows/ci.yml/badge.svg)](https://github.com/alxzndr/railduino-loxone-fw/actions/workflows/ci.yml)
[![Security](https://github.com/alxzndr/railduino-loxone-fw/actions/workflows/security.yml/badge.svg)](https://github.com/alxzndr/railduino-loxone-fw/actions/workflows/security.yml)
[![Release](https://img.shields.io/github/v/release/alxzndr/railduino-loxone-fw?sort=semver)](https://github.com/alxzndr/railduino-loxone-fw/releases/latest)
[![License](https://img.shields.io/badge/license-GPL--3.0-blue)](LICENSE)

Replacement firmware for [Railduino](https://github.com/PavSedl/RAILDUINO) DIN-rail
modules used as digital inputs for light switches, typically feeding a Loxone
Miniserver over UDP.

It speaks the **same UDP protocol as the stock firmware**, so an existing Loxone
configuration keeps working unchanged. What it fixes is everything underneath:
switch presses that arrive twice, or not at all.

> If your lights sometimes toggle twice from one press, sometimes ignore you, or
> end up in the wrong state, [docs/why.md](docs/why.md) has the captured evidence
> of what causes it. It is not your wiring.

## What was wrong

Three bugs in the stock firmware compound into unreliable switching:

1. **Debouncing that amplified bounce.** The scan accepted the first edge after
   5 ms, but on a bouncing contact it updated its candidate state *without
   restarting the timer*, so every later bounce edge was accepted instantly. One
   press could emit several `1`/`0` pairs. Captured on a held button:

   ```
   [20:49:47.406] rail1 di7 1
   [20:49:47.911] rail1 di7 0     <- released? no: still held
   [20:49:48.416] rail1 di7 1
   [20:49:48.416] rail1 di7 0
   [20:49:48.921] ...repeating every ~505 ms
   ```

2. **A main loop that blocked for up to half a second** - the webserver read one
   HTTP request for up to 500 ms, `/status` could run a full 1-Wire scan inside
   the HTTP handler, and the TCP health probe blocked. Inputs are not scanned
   during any of that, so a short press can vanish without trace.

3. **Fire-and-forget broadcast UDP.** Each change was sent once, with no
   acknowledgement and no periodic refresh, so a single dropped datagram left the
   controller wrong until someone touched the switch again.

## What this does instead

- **A real debounce integrator** - a change must persist for `DEBOUNCE_MS`
  (default 20 ms), and any flicker back restarts the timer. One clean event per
  press and per release, regardless of contact quality.
- **Nothing blocks.** No `delay()`, no `String`, no webserver, no DHCP-on-boot
  stall, no RS485, no Modbus, no 1-Wire. The features you aren't using were
  removed rather than left running.
- **Lost packets self-repair.** Every state change is sent twice, and the full
  state of all inputs is re-broadcast every 10 seconds. A repeated identical
  value creates no edge in Loxone, so this is invisible there - but a lost event
  costs at most ten seconds of staleness instead of persisting indefinitely.
- **Ethernet recovery driven by evidence**, not by a timer: the W5100 is
  hardware-reset after consecutive send failures, not torn down every 10 seconds
  as routine maintenance.
- **Telemetry** - heartbeat, uptime, free memory, send failures, Ethernet resets,
  and a boot message carrying the **reset cause**, so a watchdog reboot is
  visible instead of silent.
- **Static allocation throughout.** Nothing to fragment, nothing that degrades
  after weeks of uptime - so no nightly reboot is needed to keep it responsive.

Footprint: about 8% of flash and 11% of RAM on the Mega 2560.

## Hardware

Railduino 1.3 (Arduino Mega 2560 + WIZnet W5100 Ethernet shield). The pin map is
taken from the official firmware. Later Railduino revisions use a **different**
pin map - see [docs/firmware.md](docs/firmware.md#porting-to-other-railduino-revisions)
before trying this on 2.0 or 2.1 hardware.

## Quick start

### Just want to try it? Use a precompiled build

Every release ships a flashable `.hex` built from the default config:
**[latest release](../../releases/latest)**.

```sh
avrdude -p m2560 -c wiring -P /dev/ttyUSB0 -b 115200 -D \
        -U flash:w:railduino-switch-fw-<version>-mega2560.hex:i
```

**With DIP 4 ON the module uses DHCP, so that binary works on any network
unmodified** - nothing to configure, nothing to compile. Set DIP 1-3 to the
address you want and it starts reporting.

With DIP 4 OFF it uses the compiled-in static address, `192.168.1.(100 +
address)` via gateway `192.168.1.1`. If that isn't your subnet, build it
yourself - it's one command, below.

### Building it yourself

1. Edit [`firmware/railduino_switch_fw/config.h`](firmware/railduino_switch_fw/config.h) -
   at minimum the network block.
2. Build and flash over USB:

   ```sh
   sh tools/flash.sh                                  # auto-detects the port
   sh tools/flash.sh --port /dev/cu.usbserial-XXXX
   ```

   The port name depends on which USB chip your board was built with, not on the
   Railduino revision: CH340 and FTDI boards appear as `usbserial` on macOS and
   `ttyUSB0` on Linux, boards using an ATmega16U2 as `usbmodem` and `ttyACM0`.
   Two modules in the same installation can differ. `flash.sh` tries all four.

   Or open the sketch in the Arduino IDE and upload to "Arduino Mega 2560".
   Requires the `Ethernet` library (2.x).

3. **Check the DIP switches** - DIP 1-3 are the address, DIP 4 selects DHCP.
   An existing module needs no changes; see below.
4. Verify:

   ```sh
   python3 tools/serial_console.py --cmd s            # needs pyserial
   ```

**Back up first.** Dump the existing firmware so you can always return to it:

```sh
avrdude -p m2560 -c wiring -P /dev/cu.usbserial-XXXX -b 115200 -D \
        -U flash:r:original_firmware.hex:i
sh tools/flash.sh --restore                          # writes backup/ back
```

### DIP switches

| DIP | Meaning |
|---|---|
| 1 | address bit 0 |
| 2 | address bit 1 |
| 3 | address bit 2 |
| 4 | OFF = static IP, ON = DHCP |

Addresses 0-7 are on the same switches the stock firmware used, so **reflashing a
module in place needs no switch changes** - it keeps its identity. What you give
up is addresses 8-15, since DIP 4 now selects static or DHCP.

The switches are read at boot. After moving one, press the reset button on the
board and the module comes back with its new address or addressing mode.

## Protocol

Unchanged from the stock firmware for inputs and relays, so an existing Loxone
configuration keeps working. Setting one up from scratch:
**[docs/loxone.md](docs/loxone.md)**. Protocol detail: [docs/protocol.md](docs/protocol.md).

| Direction | Message |
|---|---|
| module -> controller | `rail1 di7 1` / `rail1 di7 0` |
| controller -> module | `rail1 do3 on` / `rail1 do3 off` (`ro3` also accepted) |
| controller -> module | `rail1 rst` |

Ports: module listens on **44444**, broadcasts to **255.255.255.255:55555**.

New, additive messages the controller simply ignores: `alive`, `stats`, `boot`,
`relays`, and a `mirror <ip>` command. These exist for monitoring.

In Loxone that means a **Virtual UDP Input** on port 55555 with the sender
address left empty, one command per switch recognising `rail1 di1 \v`, and a
**Virtual Output** at `/dev/udp/<module-ip>/44444` for the relays.

> The one setting people get wrong: in the Virtual UDP Input command, **"Use as
> digital input" must stay unchecked**, or switches appear to need double
> presses. [docs/loxone.md](docs/loxone.md) explains why.

## Optional: monitoring

Entirely optional - the firmware is useful on its own. If you want history and
alerts, [`integrations/`](integrations/) contains what one working setup uses:

- **[Home Assistant](integrations/home-assistant/)** - a local add-on that turns
  the UDP stream into MQTT discovery, giving one HA device per module with 24
  input sensors, 12 commandable relay switches and diagnostics, plus a package of
  alert automations (module offline, watchdog reboot, collector offline).
- **[Grafana + InfluxDB](integrations/grafana/)** - dashboard and alert-rule
  generators.

Both need their addresses and credentials filled in; see each directory's README.

## Documentation

| Document | What's in it |
|---|---|
| [docs/loxone.md](docs/loxone.md) | **Configuring Loxone** - Virtual UDP Input, Virtual Output, and what to check when nothing arrives |
| [docs/firmware.md](docs/firmware.md) | Design, every tunable, the serial console, porting notes |
| [docs/protocol.md](docs/protocol.md) | Exact UDP message formats and addressing |
| [docs/why.md](docs/why.md) | The diagnosis, with captured evidence |

## Contributing

Pin maps for Railduino 2.0/2.1 and field reports are the most useful things
anyone can send. See [CONTRIBUTING.md](CONTRIBUTING.md).

## Status and scope

Written for, and running on, a small home installation - a handful of modules
carrying light switches. It is deliberately narrow: **digital inputs and relays
only**. If you need 1-Wire sensors, analog inputs, PWM, RS485 or Modbus, the
[official firmware](https://github.com/PavSedl/RAILDUINO) supports all of them
and this one does not.

Issues and pull requests welcome, especially pin maps for Railduino 2.0/2.1,
which I don't have hardware to test.

## Credits and licence

The Railduino hardware and the original firmware are by **Ing. Pavel Sedláček**
(Sedtronic) - see [PavSedl/RAILDUINO](https://github.com/PavSedl/RAILDUINO). The
UDP protocol implemented here is theirs, originally contributed as a UDP variant
by [dusanmsk](https://github.com/dusanmsk/railduino-udp). This is an independent
reimplementation of the input path, not a patch of their code, but it exists
entirely because of their work.

GPL-3.0, matching upstream. See [LICENSE](LICENSE).
