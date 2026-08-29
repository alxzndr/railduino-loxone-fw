#!/bin/sh
# Build and flash railduino-switch-fw to a USB-connected Railduino.
#
#   ./tools/flash.sh                      auto-detect the serial port
#   ./tools/flash.sh --port /dev/cu.usbserial-XXXX   (or usbmodem / ttyUSB0 / ttyACM0)
#   ./tools/flash.sh --restore            flash backup/original_firmware.hex back
#
# Note: opening the serial port resets the board. Relays drop to OFF and inputs
# are unreported for a few seconds - don't do this casually on a live device.
#
# Dump the existing firmware first, so --restore has something to write back:
#   avrdude -p m2560 -c wiring -P <port> -b 115200 -D \
#           -U flash:r:backup/original_firmware.hex:i
set -e

HEX=firmware/build/railduino_switch_fw.ino.hex
AVRDUDE="$HOME/Library/Arduino15/packages/arduino/tools/avrdude/8.0.0-arduino1/bin/avrdude"
PORT=""
RESTORE=0

while [ $# -gt 0 ]; do
    case "$1" in
        --port) PORT="$2"; shift 2 ;;
        --restore) RESTORE=1; shift ;;
        *) echo "unknown argument: $1" >&2; exit 2 ;;
    esac
done

if [ -z "$PORT" ]; then
    # Which of these a module shows up as depends on the USB chip it was built
    # with, not on the Railduino revision: CH340 and FTDI boards enumerate as
    # usbserial/ttyUSB, ones using an ATmega16U2 as usbmodem/ttyACM. Modules from
    # the same batch have been seen to differ.
    PORT=$(ls /dev/cu.usbserial-* /dev/cu.usbmodem* \
              /dev/ttyUSB* /dev/ttyACM* 2>/dev/null | head -1)
    [ -n "$PORT" ] || { echo "no USB serial port found; pass --port" >&2; exit 1; }
    echo "port: $PORT (auto-detected)"
fi

if [ "$RESTORE" = "1" ]; then
    HEX=backup/original_firmware.hex
    echo "RESTORING ORIGINAL FIRMWARE from $HEX"
else
    echo "--- build"
    arduino-cli compile --fqbn arduino:avr:mega --output-dir firmware/build firmware/railduino_switch_fw
fi

echo "--- flash $HEX"
"$AVRDUDE" -p m2560 -c wiring -P "$PORT" -b 115200 -D -U "flash:w:$HEX:i"

echo
echo "done. The device sends a 'boot' packet and its full input state within a second."
echo "To watch it:  python3 tools/serial_console.py --port $PORT"
