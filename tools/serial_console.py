#!/usr/bin/env python3
"""Interactive serial console for a USB-connected Railduino.

    python3 tools/serial_console.py                      auto-detect the port
    python3 tools/serial_console.py --port /dev/cu.usbserial-XXXX
    python3 tools/serial_console.py --cmd s              run one command and exit

Firmware commands: s=status  v=toggle verbose  R=resend all inputs
                   m <ip>=set mirror  M=mirror off  W=watchdog self-test

Needs pyserial (pip install pyserial). Opening the port RESETS the board.
"""
import argparse
import glob
import sys
import threading
import time

try:
    import serial
except ImportError as exc:
    raise SystemExit("pyserial missing:  pip install pyserial") from exc

parser = argparse.ArgumentParser()
parser.add_argument("--port")
parser.add_argument("--baud", type=int, default=115200)
parser.add_argument("--cmd", help="send one command, print the reply, exit")
args = parser.parse_args()

port = args.port or next(iter(glob.glob("/dev/cu.usbserial-*")), None)
if not port:
    raise SystemExit("no /dev/cu.usbserial-* found; pass --port")

ser = serial.Serial(port, args.baud, timeout=0.3)
print(f"--- {port} @ {args.baud} (opening the port resets the board)")

if args.cmd:
    time.sleep(2.5)                     # let the board finish booting
    ser.reset_input_buffer()
    ser.write((args.cmd + "\n").encode())
    deadline = time.time() + 2.0
    while time.time() < deadline:
        line = ser.readline()
        if line:
            sys.stdout.write(line.decode("utf-8", errors="replace"))
    ser.close()
    sys.exit(0)


def reader():
    while True:
        line = ser.readline()
        if line:
            sys.stdout.write(line.decode("utf-8", errors="replace"))
            sys.stdout.flush()


threading.Thread(target=reader, daemon=True).start()
print("--- type a command (s, v, R, m <ip>, M) or Ctrl-C to quit")
try:
    for line in sys.stdin:
        ser.write(line.rstrip("\n").encode() + b"\n")
except KeyboardInterrupt:
    pass
finally:
    ser.close()
