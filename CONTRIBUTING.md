# Contributing

This is a small firmware for specific hardware, so the most useful contributions
are concrete: a pin map, a reproduction, a fix for something that bit you.

## Especially wanted

- **Pin maps for Railduino 2.0 and 2.1.** I only have 1.3 hardware. If you get
  this running on a later revision, the arrays at the top of the sketch plus a
  note on what you changed is a genuinely valuable PR - see
  [docs/firmware.md](docs/firmware.md#porting-to-other-railduino-revisions).
- **Field reports.** "Ran for three months on four modules, no resets" is worth
  knowing, and so is the opposite.
- **Controllers other than Loxone.** The protocol is plain text UDP; if you have
  it feeding openHAB, Home Assistant directly, or Node-RED, a short note in the
  docs helps the next person.

## Building

```sh
arduino-cli core install arduino:avr
arduino-cli lib install Ethernet
arduino-cli compile --fqbn arduino:avr:mega --output-dir build firmware/railduino_switch_fw
```

CI runs the same compile, `ruff` over the Python, `shellcheck` over the shell
scripts, and `cppcheck` over the firmware. To check locally before pushing:

```sh
ruff check .
cppcheck --enable=warning,performance,portability --suppress=missingIncludeSystem \
         --suppress=missingInclude --language=c++ --std=c++17 \
         firmware/railduino_switch_fw/railduino_switch_fw.ino
```

## Things worth knowing before you change the firmware

**The main loop must not block.** The whole point of this firmware is that a
button press is never missed, and every millisecond the loop spends elsewhere is
a millisecond it isn't scanning inputs. No `delay()`, no blocking reads, no
webserver. If something needs to wait, give it a timestamp and check it on a
later pass.

**No dynamic allocation.** No `String`, no `malloc`, no growing buffers. The Mega
has 8 KB of SRAM and this firmware runs for months at a time; heap fragmentation
is the classic cause of an Arduino that dies after three weeks. CI reports the
static footprint on every build - if it moves, something started allocating.

**The wire protocol is a compatibility surface.** People have Loxone
configurations built against `railN diX 1`. Adding new message types is fine - a
controller ignores what it doesn't recognise - but changing or removing the
existing input and relay formats breaks installations silently. Bump the version
and say so loudly in `CHANGELOG.md` if you ever must.

**Test on hardware.** This talks to physical switches and relays; a change that
compiles proves very little. Say what you tested on in the PR.

## Releases

Tag it and CI publishes the binary:

```sh
# bump FW_VERSION in firmware/railduino_switch_fw/config.h and add a CHANGELOG entry first
git tag v1.5.0 && git push origin v1.5.0
```

The release workflow refuses to publish if the tag and `FW_VERSION` disagree,
because a binary that misreports its own version makes every later bug report
ambiguous.
