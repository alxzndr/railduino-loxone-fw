#pragma once

// ===========================================================================
//  EDIT THIS FILE, THEN FLASH. Everything site-specific lives here.
//  The defaults below are placeholders - the network settings certainly need
//  changing, the rest usually don't.
// ===========================================================================

#define FW_NAME    "railduino-switch-fw"
#define FW_VERSION "1.8.0"

// --- Addressing ------------------------------------------------------------
// DIP 1-3: board address 0-7 (DIP 1 = bit 0), selecting the "railN" prefix,
//          the MAC suffix and, in static mode, the IP.
// DIP 4  : OFF = static IP (below), ON = DHCP
//
// The stock firmware used all four switches as a 0-15 address. Keeping the
// address on DIP 1-3 means addresses 0-7 sit on exactly the same switches as
// before, so an existing module keeps its identity when reflashed - only
// addresses 8-15 are given up, and DIP 4 gains a meaning.
//
// The switches are read once, at boot. To change a module's address or its
// addressing mode, move the switch and press the reset button on the board.

// --- Network ---------------------------------------------------------------
// Static address: device IP = <OCTET1>.<OCTET2>.<OCTET3>.(IP_BASE + address).
// With the values below, address 1 lands on 192.168.1.101.
#define IP_OCTET1 192
#define IP_OCTET2 168
#define IP_OCTET3 1
#define IP_BASE_LAST_OCTET 100
#define GATEWAY_IP IPAddress(192, 168, 1, 1)
#define SUBNET_MASK IPAddress(255, 255, 255, 0)

// DHCP (DIP 4 ON). Kept under the 8 s watchdog because the Ethernet chip can be
// re-initialised from the main loop, where the watchdog is already armed. If no
// lease is obtained the module falls back to its static address rather than
// sitting there dead - a switch that works on the wrong IP beats one that
// doesn't work at all.
#define DHCP_TIMEOUT_MS 5000UL
#define DHCP_RESPONSE_TIMEOUT_MS 2000UL
#define DHCP_MAINTAIN_MS 1000UL

// Ports and broadcast target. These match the stock Railduino firmware, so an
// existing Loxone configuration keeps working - change them only if you know
// why you are changing them.
#define UDP_LISTEN_PORT 44444          // commands from the controller arrive here
#define UDP_SOURCE_PORT 55554          // our sending socket binds here
#define UDP_TARGET_PORT 55555          // the controller's UDP input listens here
#define UDP_TARGET_IP IPAddress(255, 255, 255, 255)

// --- Input handling --------------------------------------------------------
#define NUM_DIG_INPUTS 24
#define DEBOUNCE_MS 20                 // new state must persist this long to commit
#define BOOT_SETTLE_MS 200             // scan-only period after boot before first send

// Send each state-change packet this many times. A controller holds the last
// value it received, so a repeated identical value creates no extra edge - it
// only survives a single lost datagram.
#define EVENT_REPEAT 2

// --- Periodic full-state refresh -------------------------------------------
// Every REFRESH_MS the current state of all inputs is re-broadcast, one channel
// every REFRESH_STAGGER_MS. Identical values create no edges, so this is
// invisible to the controller; it heals any lost event packet within one
// refresh period.
#define REFRESH_MS 10000UL
#define REFRESH_STAGGER_MS 25

// --- Relays ----------------------------------------------------------------
#define NUM_RELAYS 12

// --- Ethernet recovery -----------------------------------------------------
#define TX_FAIL_LIMIT 8                // consecutive send failures before W5100 re-init
#define ETH_RETRY_MS 10000UL           // retry interval when no shield / init failed

// --- Telemetry -------------------------------------------------------------
#define STATS_MS 60000UL               // periodic "railN stats ..." broadcast

// Optional: unicast a copy of every outgoing message to a monitoring host, in
// addition to the broadcast. Needed when the collector is on another subnet,
// since broadcasts don't cross routers. Set COLLECTOR_ENABLED to 1 and put your
// collector's address below; a "mirror <ip>" command can still override it at
// runtime, and that override is remembered in EEPROM.
#define COLLECTOR_IP IPAddress(192, 168, 1, 10)
#define COLLECTOR_ENABLED 0

// Telemetry must never cost switch latency. A W5100 unicast to an address it
// cannot resolve blocks for its whole retransmission budget - 200 ms x 8
// retries, measured at about 1.8 s on the bench with the cable out - and still
// reports success, so send-failure counting never sees it. The main loop scans
// no inputs for that entire time. A broadcast needs no resolution and is
// unaffected, and the broadcast is what the controller listens to, so when the
// unicast mirror turns slow the mirror is what gets dropped. It is retried once
// every MIRROR_RETRY_MS, so monitoring returns on its own once the path is back.
#define MIRROR_SLOW_MS 100UL           // a healthy mirror send is well under 1 ms
#define MIRROR_SLOW_LIMIT 2            // consecutive slow sends before suspending
#define MIRROR_RETRY_MS 60000UL        // stay suspended this long, then probe once

// --- EEPROM layout ---------------------------------------------------------
// Deliberately starts at 64. The Ariadne network bootloader - the one realistic
// route to over-the-air updates on this hardware - reserves bytes 0-63 for its
// own network config, and byte 2 is its "application image is valid" flag. An
// application storing anything at byte 2 would leave a module that had Ariadne
// installed stuck in its TFTP bootloader forever, no longer acting as a
// controller. Staying above 63 costs nothing (the ATmega2560 has 4 KB of
// EEPROM) and keeps that door open.
#define EEPROM_MAGIC_ADDR 64
#define EEPROM_MAGIC_VALUE 0x5A
#define EEPROM_MIRROR_EN_ADDR 65
#define EEPROM_MIRROR_IP_ADDR 66       // 4 bytes

// --- Serial console --------------------------------------------------------
#define SERIAL_BAUD 115200
