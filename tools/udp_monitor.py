#!/usr/bin/env python3
"""Listen for Railduino UDP packets (port 55555) and print them with timestamps.

If this machine shares a subnet with the modules, their broadcasts arrive here
on their own. If it doesn't, point a module's unicast mirror at this host
instead - over UDP:

    python3 tools/send_command.py rail1 "mirror <this-host-ip>"

or on the serial console: `m <this-host-ip>`. Remember to set it back
afterwards, since the mirror is remembered in EEPROM.

Usage: python3 udp_monitor.py [--port 55555]
"""
import argparse
import datetime
import socket

parser = argparse.ArgumentParser()
parser.add_argument("--port", type=int, default=55555)
args = parser.parse_args()

sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
sock.bind(("0.0.0.0", args.port))
print(f"listening on 0.0.0.0:{args.port}")

last = {}
while True:
    data, addr = sock.recvfrom(2048)
    now = datetime.datetime.now()
    ts = now.strftime("%H:%M:%S.%f")[:-3]
    text = data.decode("ascii", errors="replace").strip()
    # show inter-arrival time per message key (e.g. "rail1 di7") to make
    # debounce/refresh behavior visible at a glance
    key = " ".join(text.split()[:2])
    delta = ""
    if key in last:
        delta = f"  (+{(now - last[key]).total_seconds():.3f}s)"
    last[key] = now
    print(f"[{ts}] {addr[0]}:{addr[1]}  {text}{delta}", flush=True)
