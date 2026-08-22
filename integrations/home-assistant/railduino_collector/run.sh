#!/bin/sh
# collector.py reads /data/options.json itself - no jq/env dance needed.
exec python3 -u /collector.py
