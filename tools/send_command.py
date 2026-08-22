#!/usr/bin/env python3
"""Send a command to a Railduino over UDP (port 44444).

    python3 tools/send_command.py rail1 "mirror 192.168.1.10"  # aim telemetry at a collector
    python3 tools/send_command.py rail1 "mirror off"
    python3 tools/send_command.py rail1 "do3 on"            # relay 3 on
    python3 tools/send_command.py rail1 rst                 # reboot the module

The device IP is derived from the address in the name using --base
(default 192.168.1.), so rail1 -> 192.168.1.101. Pass --ip to override. Commands are fire-and-forget UDP; there is no reply, so
verify the effect on the telemetry stream or the serial console.
"""
import argparse
import socket

parser = argparse.ArgumentParser()
parser.add_argument("device", help="device name, e.g. rail1")
parser.add_argument("command", help="command payload, e.g. 'do3 on'")
parser.add_argument("--base", default="192.168.1.", help="first three octets of the module subnet")
parser.add_argument("--offset", type=int, default=100, help="IP_BASE_LAST_OCTET from config.h")
parser.add_argument("--ip", help="override the derived device IP")
parser.add_argument("--port", type=int, default=44444)
args = parser.parse_args()

if not args.device.startswith("rail") or not args.device[4:].isdigit():
    raise SystemExit(f"device should look like rail1, got {args.device!r}")

ip = args.ip or f"{args.base}{args.offset + int(args.device[4:])}"
packet = f"{args.device} {args.command}".encode()

sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
sock.sendto(packet, (ip, args.port))
print(f"sent to {ip}:{args.port}  ->  {packet.decode()}")
