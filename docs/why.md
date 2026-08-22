# Why this firmware exists

The symptom was lights that behaved unpredictably: a press that did nothing, a
press that toggled twice, a light that ended up in the wrong state. It looked
like flaky wiring or a flaky network. It was neither.

This is what an evening of live capture against a running module found. If you
are chasing the same symptom, the traces below are worth comparing against your
own - a serial console at 115200 baud, or `nc -ul 55555`, shows you the same
thing.

## First: know what you are actually running

Dump the flash before changing anything, and check the embedded strings against
the published firmwares. The module examined here turned out to be running a
locally patched static-IP variant of the official 1.3 firmware - not any public
build, and not what its owner assumed.

```sh
avrdude -p m2560 -c wiring -P /dev/cu.usbserial-XXXX -b 115200 -D \
        -U flash:r:original_firmware.hex:i
```

Keep that file. It is your rollback, and it takes about ten seconds to write
back.

## The three bugs

**1. Debouncing that amplified bounce instead of suppressing it.** The stock scan
waits 5 ms before accepting a change, but when the contact bounces it updates its
candidate state *without restarting the timer* - so every bounce edge after the
first is accepted immediately. One press could emit several `1`/`0` pairs.

Captured live, while a button was held:

```
[20:49:47.406] rail1 di7 1
[20:49:47.911] rail1 di7 0     <- released? no: still held
[20:49:48.416] rail1 di7 1
[20:49:48.416] rail1 di7 0
[20:49:48.921] ...repeating every ~505 ms
```

If Loxone toggles on rising edges, one press becomes two, three or five,
depending on how long a finger rests on the button.

**2. A main loop that blocked for up to half a second.** The webserver read one
HTTP request for up to 500 ms, a `/status` request could run a full 1-Wire scan
inside the HTTP handler, the TCP health probe blocked, and RS485 sends held a
`delay()`. Inputs are not scanned during any of that. The 505 ms period in the
capture is that loop, and any press falling entirely inside a blocked window is
lost with no trace.

**3. Fire-and-forget broadcast UDP.** Each state change was sent exactly once, as
a broadcast, with no acknowledgement, no retry and no periodic state refresh. A
single dropped datagram left Loxone wrong until someone next touched the switch.
The vendor's own repository has an open issue about the absence of any
comms-loss failsafe, and the project's own `TODO.txt` lists both "repeat DI
status after some time" and "debouncing of DIs" as never-done work.

Aggravating factors in the same code family: heavy use of Arduino `String` on an
8 KB-RAM AVR (heap fragmentation, the classic cause of hangs after weeks of
uptime), an Ethernet "health check" that tore down both UDP sockets every ten
seconds, and a deliberate `while(true){}` to force a watchdog reboot when a TCP
probe to the gateway's port 80 failed - which a router without plain HTTP on
port 80 turns into a permanent ten-second reset loop.

## What replaced it

[`railduino-switch-fw`](firmware.md): the same protocol on the wire, a proper
debounce integrator, a loop with nothing blocking in it, duplicate event packets
plus a ten-second full-state refresh so lost packets self-repair, Ethernet
recovery driven by actual send failures, and no `String` anywhere.

Verified on the live module the same evening: single clean events per press,
stable holds with no phantom pulses, rapid repeated presses all captured, and a
flat memory profile. After ten hours: 85,000 packets sent, zero send failures,
zero Ethernet resets, free memory unchanged to the byte.

## One thing firmware cannot fix

Field reports link Railduino lock-ups to **electrical noise from relay
switching** - users on the Czech forums describe modules freezing whenever
particular contactors switch. If your Ethernet-reset counter starts climbing,
that is hardware to fix: flyback diodes across relay coils, 24 V coils rather
than 230 V, and distance between power and signal wiring. No firmware makes an
unsuppressed inductive kick go away.
