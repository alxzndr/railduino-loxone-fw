# Configuring Loxone

Two objects in Loxone Config carry everything: a **Virtual UDP Input** that
receives switch states from the modules, and a **Virtual Output** that sends
relay commands back. Neither changes between this firmware and the stock one, so
an existing configuration keeps working - this page is for setting one up from
scratch.

Menu labels shift a little between Loxone Config versions; the values below are
what matters.

## Inputs: switches into Loxone

### 1. Create the Virtual UDP Input

Add a **Virtual UDP Input** to the Miniserver (Peripherals tree -> right-click the
Miniserver -> *Add virtual input* -> *Virtual UDP Input*).

| Field | Value | Why |
|---|---|---|
| Name | e.g. `UDP Railduino states` | free choice |
| **UDP receive port** | **55555** | the port the modules send to |
| **Sender address** | **leave empty** | the modules broadcast; pinning a sender address here is the usual reason nothing arrives |

One Virtual UDP Input is enough for the whole fleet - every module's messages
arrive on the same port, and the commands underneath tell them apart.

### 2. Add one command per input

Under that Virtual UDP Input, add a **Virtual UDP Input Command** for each switch
you want to use:

| Field | Value |
|---|---|
| Name | e.g. `R1 DI1` |
| **Command recognition** | `rail1 di1 \v` |
| **Use as digital input** | **unchecked** |
| Value range | 0 ... 1 |

`\v` is where Loxone parses the value out of the message, so `rail1 di1 \v`
matches `rail1 di1 1` and `rail1 di1 0` and gives you 1 or 0.

Note the module number in the string: `rail1 di1 \v` matches **module 1, input
1**. Module 2's first input is `rail2 di1 \v`. The number comes from DIP
switches 1-3.

> **Leave "Use as digital input" unchecked.** This is the single most common
> configuration mistake, and the official Railduino FAQ calls it out too:
> switches appear to need double presses when it's ticked. It also matters
> specifically for this firmware, which re-sends every input's current state
> every 10 seconds so that a lost packet repairs itself. Taken as a *value*, a
> repeated `1` when the input is already 1 changes nothing and is invisible.

### 3. Wire it up

The command now behaves like an analog input carrying 0 or 1. Connect it to
whatever the switch should do:

- a momentary push button -> **Pushbutton** block, or straight into a
  **Lighting controller**
- a maintained contact (window sensor, float switch) -> use the value directly

Because the firmware debounces properly, one physical press produces exactly one
0->1 transition and one 1->0 on release. If you see two, the problem is in the
Loxone configuration, not the module - check that box again.

## Outputs: relays from Loxone

### 1. Create the Virtual Output

Add a **Virtual Output** (right-click the Miniserver -> *Add virtual output*):

| Field | Value |
|---|---|
| Name | e.g. `UDP Railduino commands` |
| **Address** | `/dev/udp/192.168.1.101/44444` |

The address is the **module's own IP** and port **44444**. Unlike the input side,
this is unicast, so one Virtual Output per module.

> If a module runs in DHCP mode (DIP 4 ON), give it a fixed lease on your router
> before pointing a Virtual Output at it - otherwise the address here goes stale
> the day it gets a different one. Inputs are unaffected either way, since those
> are broadcast.

### 2. Add one command per relay

Under it, add a **Virtual Output Command** per relay:

| Field | Value |
|---|---|
| Name | e.g. `R1 DO1` |
| **Command on** | `rail1 do1 on` |
| **Command off** | `rail1 do1 off` |

Connect a digital signal to it and the relay follows.

There is no acknowledgement: the module doesn't tell Loxone whether the relay
actually switched. If a relay matters, the field-proven trick is to feed an
auxiliary contact of the contactor back into a Railduino input, so Loxone can
verify the result instead of assuming it. (This firmware does report relay state
in a `relays` message, but Loxone has no natural place to consume it - the
Home Assistant integration uses it.)

## Reference: every string

With module address 1. Change the digit for other modules.

| What | Loxone side | String |
|---|---|---|
| Digital input 1-24 | UDP Input Command recognition | `rail1 di1 \v` ... `rail1 di24 \v` |
| Relay 1-12 on | Virtual Output Command, on | `rail1 do1 on` ... `rail1 do12 on` |
| Relay 1-12 off | Virtual Output Command, off | `rail1 do1 off` ... `rail1 do12 off` |
| Reboot the module | Virtual Output Command, on | `rail1 rst` |

`ro1 on` is accepted as a synonym of `do1 on`, for compatibility with the 2.x
firmware dialect.

## When nothing arrives

Work down this list - it's roughly in order of how often each one is the answer.

1. **Is the sender address on the Virtual UDP Input empty?** A pinned address
   plus broadcast traffic is the classic silent failure.
2. **Is the Miniserver on the same subnet as the modules?** They broadcast to
   `255.255.255.255`, which routers do not forward. Different VLANs mean no
   packets, with nothing in any log to say so.
3. **Is the module actually sending?** Watch it directly:

   ```sh
   nc -ul 55555                       # any machine on the module's subnet
   python3 tools/udp_monitor.py       # same thing, with timestamps
   ```

   You should see a burst of `rail1 diN ...` every 10 seconds even when nobody
   touches anything. If that's silent, it's the module or the network, not
   Loxone. The serial console (`s`) will say whether it thinks Ethernet is up.
4. **Does the command recognition match exactly?** `rail1 di1 \v`, with the
   module number you actually set on the DIP switches - not the one you meant to.
5. **Switches need two presses?** "Use as digital input" is ticked.

For the protocol itself - ports, message formats, telemetry - see
[protocol.md](protocol.md).
