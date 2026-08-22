# backup/

Put your dumped original firmware here as `original_firmware.hex` before
flashing anything, so `sh tools/flash.sh --restore` has something to write back:

```sh
avrdude -p m2560 -c wiring -P /dev/cu.usbserial-XXXX -b 115200 -D \
        -U flash:r:backup/original_firmware.hex:i
```

Restoring takes about ten seconds and needs no controller-side changes - both
firmwares speak the same protocol.
