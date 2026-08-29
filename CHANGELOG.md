# Changelog

## 1.8.0
- **An unreachable collector could stall the main loop.** Every packet is
  broadcast and, if a collector address is set, also unicast to it. A unicast to
  an address the module cannot reach blocks for the W5100's whole retransmission
  budget - 200 ms times eight retries, measured at 1.8 s on the bench - and still
  reports success, so send-failure counting never noticed and Ethernet recovery
  never ran. No inputs are scanned during that. The trigger that matters is not
  an unplugged cable but a gateway failing while the local network stays up: the
  controller is still reachable by broadcast, yet every module would stall
  1.8 s per packet reaching for a collector behind a dead router.
  The mirror is now timed and suspended after two slow sends, retried once a
  minute, and resumes on its own. Verified on hardware: the gap between input
  packets went from 1822 ms back to the configured 25 ms.
- `stats` gained an `msus` field counting mirror suspensions.

## Unreleased
- `tools/flash.sh` finds the module whatever its USB chip is. It looked only for
  `/dev/cu.usbserial-*`, so a board using an ATmega16U2 (which enumerates as
  `usbmodem`, or `ttyACM` on Linux) was invisible to it. Two modules from the
  same installation turned out to differ here. Tooling only - the 1.7.0 firmware
  binary is unaffected.

## 1.7.0
- **Reset causes were never reported.** Every reboot came back as `cause=?`,
  which made the watchdog alert impossible to trigger: the Mega's bootloader
  reads and clears `MCUSR` before the sketch runs, so the register the firmware
  was reading always held zero. The reason is now carried across the reset in
  `.noinit` SRAM, written by a watchdog interrupt that fires one period before
  the reset. Causes are `P` power-on, `E` external reset, `C` commanded by
  `rst`, and `W` watchdog. Verified on hardware by provoking all four.
- Runtime DIP polling removed. The board has a reset button, so a switch change
  only ever needed a manual restart, and a module can no longer restart itself
  because something brushed a switch. Move a switch, press reset.
  The `reboot dip=<n>` message is gone with it.

## 1.6.0 (not released separately; included in 1.7.0)
- EEPROM storage moved from bytes 0-5 to 64-69. Bytes 0-63 are reserved by the
  Ariadne network bootloader, and its byte 2 is the "image valid" flag: a module
  running Ariadne with an application that writes there would be stranded in the
  TFTP bootloader instead of running. Nothing else changes; the mirror setting
  is simply re-read as unset once, then re-saved.

## 1.5.0
- DHCP moved from DIP 1 to **DIP 4**, so the address stays on DIP 1-3 and
  addresses 0-7 keep the same switch positions as the stock firmware. Reflashing
  a module in place no longer means touching the switches.
- DIP switches are now read while running: a switch held in a new position for
  1.5 s reboots the module, which is how the change takes effect and gives the
  hardware the reset button it lacks. Announced as `reboot dip=<n>`.

## 1.4.0
- DIP 1 selects DHCP; DIP 2-4 are the board address (0-7).
  *(Superseded by 1.5.0, which moves the selector to DIP 4.)*
- DHCP is bounded at 5 s and falls back to the static address rather than
  blocking; the lease is renewed once a second.
- The boot message reports the address actually in use: `ip=` and `net=`.

## 1.3.0
- Relay states reported as a `relays` bitmap, so a controller (or Home Assistant)
  can show what the hardware actually did instead of assuming its command worked.

## 1.2.0
- Optional collector address compiled in, so telemetry works on a fresh module
  with no manual step.
- Uptime counted in seconds rather than derived from `millis()`, which wraps
  every 49.7 days and would otherwise read as a phantom reboot.

## 1.1.0
- `mirror <ip>` / `mirror off` command, remembered in EEPROM.
- `stats` telemetry every 60 s; `boot` message carrying the reset cause.

## 1.0.0
- First release: debounce integrator, non-blocking main loop, duplicated event
  packets, periodic full-state refresh, evidence-driven Ethernet recovery,
  8 s watchdog, no dynamic allocation.
