# railduino-switch-fw

Firmware for Railduino 1.3 hardware (Arduino Mega 2560 + WIZnet W5100) that
carries digital switch inputs to Loxone and accepts relay commands back.

Source: [`firmware/railduino_switch_fw/`](../firmware/railduino_switch_fw/) -
`railduino_switch_fw.ino` plus `config.h` for the tunables.
Wire protocol: [protocol.md](protocol.md). Why it was written: [why.md](why.md).

Current version **1.2.0**. Footprint: 6% of flash, 9% of RAM - the Mega is not
remotely stressed by this.

## What it does

A single non-blocking superloop, run as fast as the CPU allows:

1. **Scan the 24 inputs** and feed each through a debounce integrator.
2. **Run the refresh cycle** - one input's state re-sent every 25 ms, all 24 every 10 s.
3. **Drain incoming commands** (up to four datagrams per pass).
4. **Poll the serial console**, blink the status LED, send telemetry when due.
5. **Kick the watchdog.**

Nothing in that loop blocks. There is no `delay()`, no `String`, no webserver, no
DHCP, no RS485, no Modbus, no 1-Wire - the features you don't use were removed
rather than left running, which is what keeps the input scan tight and the
memory static.

### Debouncing

A state change is only accepted after the new level has persisted for
`DEBOUNCE_MS` (20 ms). If the contact flickers back before that, the timer
restarts. This is what the stock firmware got wrong: it re-armed its candidate
state without restarting the timer, so once a contact started bouncing every
subsequent bounce edge was accepted instantly and sprayed onto the network.

Because the scan is driven by elapsed time rather than a loop counter, the
debounce is 20 ms of real time regardless of what else the loop is doing.

### Surviving lost packets

UDP has no delivery guarantee and the stock firmware sent each event exactly
once, so a dropped datagram meant Loxone's state stayed wrong until someone
pressed the switch again. Two layers fix that, both relying on the fact that a
repeated identical value creates no edge in Loxone:

- every state change is sent **twice**, ~1 ms apart
- the **full state of all inputs** is re-broadcast every 10 seconds

So a lost event costs at most ten seconds of staleness, and usually nothing.

### Ethernet recovery

The W5100 is known to lock up, typically after electrical noise from relay
switching. Recovery is driven by **evidence, not by a timer**: after
`TX_FAIL_LIMIT` (8) consecutive send failures the chip is hardware-reset and
re-initialised. If it isn't detected at all, that retry repeats every 10 s.

This is deliberately unlike the stock firmware, which tore down both UDP sockets
every 10 seconds as routine "maintenance" and rebooted the whole board if a TCP
probe to the gateway's port 80 failed - a healthy network with an HTTPS-only
router puts that firmware in a permanent reset loop.

An 8-second watchdog covers the case where the firmware itself hangs; the reboot
then reports `cause=W`, so it shows up in monitoring instead of passing silently.
Getting that letter out is less obvious than it looks. The AVR records a reset
cause in `MCUSR`, but the Mega's bootloader reads and clears that register before
the sketch runs, so a sketch reading it sees nothing - on this hardware a real
watchdog reset reported no cause at all. Instead the watchdog is armed in
interrupt-then-reset mode: the interrupt fires one period after the loop stops
kicking, writes `W` into a variable in `.noinit` (which the C runtime does not
clear, so it survives the reset), and then resets on a 15 ms timeout rather than
waiting out a second full period, keeping recovery at about eight seconds.

### The telemetry mirror can be dropped

If you set a collector address, every packet is broadcast *and* unicast to it, so
that monitoring works across subnets. Those two sends are not equally important:
the controller listens to the broadcast, and the unicast is only telemetry.

They also fail differently. A broadcast needs no address resolution and returns
immediately. A unicast to a destination the module cannot reach blocks for the
W5100's entire retransmission budget - its default 200 ms timeout times eight
retries. Measured on the bench with the cable pulled, one mirror send took **1.8
seconds**, during which the main loop scans no inputs at all. The chip still
reports the send as successful, so the send-failure counter never notices and the
Ethernet-recovery path never runs.

The realistic trigger is not an unplugged cable, which breaks everything anyway.
It is a gateway going down while the local network stays up: a controller on the
same subnet is still reached by broadcast without a gateway, so switches ought to
keep working perfectly, and instead every module stalls 1.8 s per packet trying
to reach a collector behind a dead router.

So the mirror is timed. Two consecutive sends slower than `MIRROR_SLOW_MS`
suspend it; it is retried once every `MIRROR_RETRY_MS` and resumes by itself when
the path comes back. Suspensions are counted in the `msus` stats field and shown
by the serial console. With the mirror suspended and the cable still out, the
measured gap between input packets returned to 25 ms - exactly the configured
stagger.

### Why there is no scheduled reboot

A nightly restart is the standard remedy for firmware that degrades as it runs.
This firmware has nothing to degrade: memory is statically allocated, there is no
heap, no `String`, no dynamic buffers, and the counters are fixed-width. Uptime
is counted rather than read from `millis()`, so the 49.7-day wrap is not an event
either.

A scheduled reboot would trade a real, if small, risk - a few seconds of dead
switches at the wrong moment, and a boot that could fail unattended - against no
measured benefit, and it would mask the very signal that tells us something is
wrong. The uptime graph climbing steadily is the evidence that nothing is
leaking; a nightly reset would erase that evidence rather than the problem.

If long-run telemetry ever shows drift - RAM trending down, `txf` or `rst`
climbing, watchdog reboots - the answer is to fix the cause it points at.

### Addressing and DHCP

DIP 1-3 are the board address and DIP 4 chooses between the compiled-in static
address and DHCP. Addresses 0-7 therefore land on the same switches the stock
firmware used, so reflashing a module in place doesn't change its identity;
only addresses 8-15 are given up. See [protocol.md](protocol.md#addressing).

The switches are read once, at boot. After moving one, press the reset button on
the board and the module comes back with its new address or addressing mode.

DHCP is bounded rather than trusted. `Ethernet.begin()` can block for up to a
minute by default, which is longer than the watchdog, so the timeout is capped
at five seconds and the watchdog is kicked either side of the call. If no lease
arrives the module falls back to its static address and keeps working. The lease
is renewed once a second via `Ethernet.maintain()`; skipping that is how the
stock firmware managed to lose its address to another device.

### Boot behaviour

Inputs are scanned for 200 ms before anything is transmitted, so the first
report is the settled state rather than power-on noise. The device then sends
its `boot` message and the state of all 24 inputs - Loxone is synchronised
within about a second of power-up, with no stale values.

Relays start OFF. This firmware does not restore relay state across a reboot;
Loxone is the authority and will reassert it.

## Configuration

Everything tunable is in `config.h`. The values that matter:

| Setting | Default | Notes |
|---|---|---|
| `DEBOUNCE_MS` | 20 | raise if a worn switch still double-fires; 50 is still imperceptible |
| `EVENT_REPEAT` | 2 | copies of each state-change packet |
| `REFRESH_MS` | 10000 | full-state resend period |
| `REFRESH_STAGGER_MS` | 25 | gap between channels, so a refresh isn't a 24-packet burst |
| `STATS_MS` | 60000 | telemetry period |
| `COLLECTOR_IP` | - | optional monitoring host; telemetry is unicast here too |
| `COLLECTOR_ENABLED` | 0 | set to 1 to enable the unicast copy |
| `TX_FAIL_LIMIT` | 8 | consecutive send failures before re-initialising the W5100 |
| `MIRROR_SLOW_MS` | 100 | a mirror send slower than this counts as stalling |
| `MIRROR_SLOW_LIMIT` | 2 | consecutive slow sends before the mirror is suspended |
| `MIRROR_RETRY_MS` | 60000 | how long it stays suspended before probing once |
| `IP_OCTET1-3`, `IP_BASE_LAST_OCTET` | 192.168.1.100 | device IP = base + DIP address |
| `GATEWAY_IP` | 192.168.1.1 | |
| `DHCP_TIMEOUT_MS` | 5000 | must stay under the 8 s watchdog |

Network identity is derived from the DIP switches at boot, so one binary serves
every device - see [protocol.md](protocol.md#addressing).

## Porting to other Railduino revisions

This targets **Railduino 1.3**. The pin map at the top of the sketch is taken
from the official 1.3 firmware:

```cpp
static const uint8_t inputPins[NUM_DIG_INPUTS] = {
    36, 34, 48, 46, 69, 68, 67, 66, 44, 42, 40, 38,
    6, 5, 3, 2, 14, 15, 16, 17, 24, 26, 28, 30
};
static const uint8_t relayPins[NUM_RELAYS] = {
    39, 41, 43, 45, 47, 49, 23, 25, 27, 29, 31, 33
};
static const uint8_t dipSwitchPins[4] = {54, 55, 56, 57};
static const uint8_t ledPin = 32;
static const uint8_t ethResetPin = 4;      // LOW pulse resets the W5100
```

**Railduino 2.0 and 2.1 use a different map** - different input and relay pins,
six DIP switches rather than four, and additional high-side/low-side outputs this
firmware doesn't know about. Copy the arrays from the matching
`FW/Railduino_2_x.ino` in the [official repository](https://github.com/PavSedl/RAILDUINO)
and check `NUM_DIG_INPUTS`, `NUM_RELAYS` and the DIP pins before flashing. Do it
on a module you can reach, not one in a wall.

Note also that 2.x hardware may carry a W5500 rather than a W5100; the Ethernet
2.x library handles both, but the hardware-reset pin may differ.

If you get a revision working, a pull request with the pin map would be
genuinely useful - I only have 1.3 hardware to test on.

## Serial console

115200 baud. **Opening the port resets the board**, so avoid it on a live device;
prefer watching the telemetry stream.

| Key | Does |
|---|---|
| `s` | status: version, address, IP, uptime, free RAM, all counters, input and relay states |
| `v` | toggle per-packet logging |
| `R` | resend the state of every input now |
| `m <ip>` | set the unicast mirror (saved to EEPROM) |
| `M` | disable the mirror |
| `W` | hang on purpose - the watchdog should reboot the board in ~8 s |

`W` is a self-test of the watchdog path: use it once on the bench, never on a
live device.

## Version history

| | |
|---|---|
| **1.8.0** | the unicast telemetry mirror is timed and suspended if it starts stalling the main loop, so a collector that has become unreachable can no longer cost switch latency |
| **1.7.0** | reset cause actually works: the bootloader clears `MCUSR`, so every reboot had been reporting `?` and the watchdog alert could never fire; the reason is now carried across the reset in `.noinit` SRAM. Runtime DIP polling removed - the board has a reset button, so a switch change only needed a manual restart, and a module can no longer restart itself because something brushed a switch |
| **1.6.0** | EEPROM moved above byte 63, the range the Ariadne network bootloader reserves; keeps a future over-the-air option open at no cost |
| **1.5.0** | DHCP moved to DIP 4 so addresses 0-7 keep the stock switch positions; DIP switches read at runtime, and a held change reboots the module |
| **1.4.0** | DIP 1 selects DHCP, DIP 2-4 are the address (0-7); DHCP falls back to the static address and renews its lease; boot message reports the address in use |
| **1.3.0** | relay states reported as a `relays` bitmap, so Home Assistant shows what the hardware actually did rather than assuming its command worked |
| **1.2.0** | collector address compiled in, so telemetry works on a fresh device with no manual step; uptime counted in seconds rather than derived from `millis()`, which wraps every 49.7 days |
| **1.1.0** | UDP `mirror` command with EEPROM persistence; `stats` telemetry; `boot` message with reset cause |
| **1.0.0** | first release: debounce, event repeats, state refresh, non-blocking loop, evidence-driven Ethernet recovery |
