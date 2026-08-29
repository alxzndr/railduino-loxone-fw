# UDP protocol

The message formats for inputs and relays are inherited from the stock Railduino
firmware and **must not change** - your controller's Virtual Inputs and Outputs
are configured against them. Everything under "Telemetry" is new and additive:
a controller that doesn't know those messages simply ignores them.

All messages are plain ASCII, space-separated, no terminator.

## Ports

| | |
|---|---|
| Device listens for commands | UDP **44444** |
| Device sends from source port | UDP 55554 |
| Device sends to | **255.255.255.255:55555** (broadcast) and, if a mirror is set, that unicast address on the same port |
| Loxone Virtual UDP Input | receive port **55555** |
| Loxone Virtual Output | `/dev/udp/<device-ip>/44444` |

Broadcasts do not cross subnets. If your Miniserver shares a subnet with the
modules it hears them natively; anything on another subnet (a monitoring host,
for instance) needs the unicast `mirror` command, which is exactly why it
exists.

## Addressing

| DIP | Meaning |
|---|---|
| 1 | address bit 0 |
| 2 | address bit 1 |
| 3 | address bit 2 |
| 4 | OFF = static IP, ON = DHCP |

DIP 1-3 form a 3-bit board address N (switch ON = bit set, so 8 modules max).
Everything else follows from it:

| | |
|---|---|
| Message prefix | `railN` |
| Static IP | set in `config.h`: `<octets>.(IP_BASE + N)`, so with the defaults rail1 is 192.168.1.101 |
| MAC | DE:AD:BE:EF:FE:(0xED + N) |

One binary therefore serves the whole fleet; nothing is compiled per device.

Addresses 0-7 sit on the same physical switches as in the stock firmware, so a
module keeps its identity when reflashed - nothing to change in the cabinet. What
is given up is addresses 8-15, since DIP 4 now selects the addressing mode.

The switches are read at boot only. After moving one, press the reset button on
the board so the module picks up its new identity.

With **DIP 4 ON** the module asks for a DHCP lease instead, renews it while
running, and reports the address it got in its `boot` message and as an entity
in Home Assistant. If no lease arrives within five seconds it falls back to the
static address above - a module reachable on the wrong address is better than
one that is dead - and says so on the serial console.

Note that Loxone addresses a module **by IP** when sending relay commands, so a
DHCP module wants a reservation on the router if you send it commands. Inputs
are unaffected: those are broadcast.

## Device -> Loxone

| Message | Meaning |
|---|---|
| `rail1 di7 1` | input 7 is now closed (button pressed) |
| `rail1 di7 0` | input 7 is now open |

Inputs are active-low in hardware; the message value is the logical state, so a
pressed button is always `1`.

Each **state change** is sent twice, about a millisecond apart, so that a single
lost datagram does not lose the event. Loxone holds the last value it received,
so a repeated identical value produces no extra edge - the duplicate is
harmless there, and the collector uses it as the marker of a genuine event.

Every 10 seconds the device also re-sends **the current state of all 24 inputs**,
one channel every 25 ms. Same reasoning: identical values create no edges, so
this is invisible to Loxone, but it means any lost event self-repairs within ten
seconds instead of persisting until someone next touches the switch.

### Telemetry (new; Loxone ignores these)

| Message | Meaning |
|---|---|
| `rail1 alive 3600` | heartbeat, every 10 s, value is uptime in seconds |
| `rail1 boot 1.4.0 cause=W ip=192.168.1.101 net=static` | sent once after boot - see reset causes below |
| `rail1 stats up=60 tx=151 txf=0 ev=0 rx=1 rst=0 ram=7289 msus=0` | every 60 s |

The reset cause is a single letter: `P` power-on, `E` external (the reset button
on the board), `C` commanded by an `rst` message, `W` **watchdog**. A `W` means
the firmware hung and the watchdog rebooted it - the one you want alerts on.

The AVR has a hardware register for this, `MCUSR`, and the firmware does not use
it: the Mega's bootloader reads and clears it before the sketch gets control, so
it always reads back as zero. The reason is carried across the reset in a small
piece of SRAM that the C runtime leaves untouched instead.

Stats fields: `up` uptime s, `tx` datagrams sent, `txf` send failures,
`ev` input events, `rx` commands accepted, `rst` Ethernet re-inits, `ram` free
bytes, `msus` times the telemetry mirror was suspended for stalling the loop.

## Loxone -> device

| Command | Effect |
|---|---|
| `rail1 do3 on` / `rail1 do3 off` | relay 3 (1-12). `ro3` is accepted too, for the 2.x dialect |
| `rail1 rst` | reboot the module |
| `rail1 mirror <collector host>` | also unicast every outgoing message here; saved to EEPROM |
| `rail1 mirror off` | stop mirroring |

A command must start with the device's own prefix followed by a space, so a
broadcast command reaches exactly one device. Anything else is counted in
`rx_ign` and dropped. Commands are fire-and-forget: there is no reply, and the
effect is visible in the telemetry stream or on the serial console.

The mirror is deliberately persistent - it survives reboots and power cuts, so
monitoring keeps working after a power failure without anyone re-arming it.
