/*
   railduino-switch-fw - reliable switch-input firmware for Railduino 1.3 hardware
   (Arduino Mega 2560 + WIZnet W5100)

   Wire-protocol compatible with the stock Railduino 1.3 UDP firmware:
     out (broadcast 255.255.255.255:55555):  "railN diX 1" / "railN diX 0"
     in  (listen :44444):                    "railN doX on" / "railN doX off" / "railN rst"
   No Loxone reconfiguration needed.

   Differences from stock, all in the name of reliability:
     - integrator debounce: a state change must persist DEBOUNCE_MS before it
       is reported; contact bounce produces exactly one event per press/release
     - nothing in the main loop blocks: no delay(), no String, no webserver,
       no RS485, no 1-wire, no Modbus, no DHCP
     - every event datagram is sent EVENT_REPEAT times and the full input
       state is re-broadcast every REFRESH_MS (identical values create no
       edges in Loxone), so a lost packet heals itself
     - W5100 is hardware-reset and re-initialized only on real send failures,
       never on a timer
     - serial console (115200) for live diagnostics and bench testing

   GPLv3, derived-from-protocol-of: Copyright (C) 2017 Ing. Pavel Sedlacek
*/

#include <SPI.h>
#include <Ethernet.h>
#include <EthernetUdp.h>
#include <EEPROM.h>
#include <avr/wdt.h>
#include <avr/interrupt.h>
#include "config.h"

// --- Railduino 1.3 hardware map (identical to stock firmware) --------------
static const uint8_t inputPins[NUM_DIG_INPUTS] = {
    36, 34, 48, 46, 69, 68, 67, 66, 44, 42, 40, 38,
    6, 5, 3, 2, 14, 15, 16, 17, 24, 26, 28, 30
};
static const uint8_t relayPins[NUM_RELAYS] = {
    39, 41, 43, 45, 47, 49, 23, 25, 27, 29, 31, 33
};
// DIP 1-3 are the board address; DIP 4 selects DHCP. See config.h.
static const uint8_t dipSwitchPins[4] = {54, 55, 56, 57};   // active low
static const uint8_t ledPin = 32;
static const uint8_t rs485TxEnablePin = 8;                  // held LOW (unused)
static const uint8_t ethResetPin = 4;                       // LOW pulse resets W5100
static const uint8_t w5100CsPin = 10;
static const uint8_t spiSsPin = 53;

// --- State -----------------------------------------------------------------
struct DebouncedInput {
    uint8_t stable;      // committed logical state, 1 = active (pin LOW)
    uint8_t candidate;   // state currently being validated
    uint8_t holdMs;      // how long candidate has persisted (saturating)
};
static DebouncedInput inputs[NUM_DIG_INPUTS];
static uint8_t relayState[NUM_RELAYS];

static uint8_t boardAddress = 0;
static char railPrefix[8];              // "railN"
static uint8_t railPrefixLen = 0;

static byte mac[6] = {0xDE, 0xAD, 0xBE, 0xEF, 0xFE, 0x00};
static IPAddress deviceIp;              // static address, also the DHCP fallback
static bool useDhcp = false;            // DIP 4
static bool dhcpActive = false;         // DHCP asked for AND a lease obtained
static unsigned long lastMaintainMs = 0;

static EthernetUDP udpSend;
static EthernetUDP udpRecv;
static bool ethUp = false;

static IPAddress mirrorIp;              // optional unicast copy of every packet
static bool mirrorEnabled = false;
static bool mirrorSuspended = false;    // dropped because it was stalling the loop
static unsigned long mirrorSuspendedMs = 0;
static uint8_t mirrorSlowCount = 0;

static bool verbose = true;

// timing
static unsigned long lastScanMs = 0;
static unsigned long bootMs = 0;
static bool bootSyncDone = false;
static unsigned long lastRefreshStartMs = 0;
static int8_t refreshChannel = -1;      // -1 = idle, else next channel to send
static unsigned long lastRefreshStepMs = 0;
static unsigned long lastEthRetryMs = 0;
static unsigned long lastBlinkMs = 0;
static unsigned long lastStatsMs = 0;
static bool bootMsgSent = false;
// Why the module last restarted. MCUSR is useless here: the Mega's bootloader
// reads and clears it before the sketch ever gets control, so it always reads
// zero - confirmed on the bench, where a deliberate watchdog reset still
// reported no cause at all. The reason is therefore carried across the reset in
// SRAM. Variables in .noinit are left alone by the C runtime, so what was
// written before a reset is still there after it.
#define RESET_MAGIC 0xB007u
static uint16_t resetMagic __attribute__((section(".noinit")));
static char resetReason __attribute__((section(".noinit")));
static char resetCause = '?';           // resolved once, at the top of setup()

// Counted rather than derived from millis(), which wraps every 49.7 days - a
// wrap would otherwise read as a reboot on the uptime graph. Good for 136 years.
static uint32_t uptimeSec = 0;
static unsigned long lastSecMs = 0;

// statistics (for the serial console)
static unsigned long statTxPackets = 0;
static unsigned long statTxFailures = 0;
static unsigned long statEvents = 0;
static unsigned long statRxCommands = 0;
static unsigned long statRxIgnored = 0;
static unsigned long statEthResets = 0;
static unsigned long statMirrorSuspends = 0;
static uint8_t consecutiveTxFail = 0;

void (*resetFunc)(void) = 0;            // jump to 0 = clean restart without WDT tricks

// ---------------------------------------------------------------------------
// Mirror persistence (EEPROM survives reflashing)
// ---------------------------------------------------------------------------
// The compiled-in collector is the default so a fresh device reports without
// any manual step; an EEPROM override, set by the "mirror" command, wins.
static void loadMirror() {
#if COLLECTOR_ENABLED
    mirrorIp = COLLECTOR_IP;
    mirrorEnabled = true;
#endif
    if (EEPROM.read(EEPROM_MAGIC_ADDR) != EEPROM_MAGIC_VALUE) {
        EEPROM.update(EEPROM_MAGIC_ADDR, EEPROM_MAGIC_VALUE);
        EEPROM.update(EEPROM_MIRROR_EN_ADDR, 0xFF);   // 0xFF = no override stored
        return;
    }
    uint8_t stored = EEPROM.read(EEPROM_MIRROR_EN_ADDR);
    if (stored == 1) {
        mirrorIp = IPAddress(EEPROM.read(EEPROM_MIRROR_IP_ADDR),
                             EEPROM.read(EEPROM_MIRROR_IP_ADDR + 1),
                             EEPROM.read(EEPROM_MIRROR_IP_ADDR + 2),
                             EEPROM.read(EEPROM_MIRROR_IP_ADDR + 3));
        mirrorEnabled = true;
    } else if (stored == 0) {
        mirrorEnabled = false;                        // explicit "mirror off"
    }
}

static void saveMirror() {
    EEPROM.update(EEPROM_MAGIC_ADDR, EEPROM_MAGIC_VALUE);
    EEPROM.update(EEPROM_MIRROR_EN_ADDR, mirrorEnabled ? 1 : 0);
    for (uint8_t i = 0; i < 4; i++) {
        EEPROM.update(EEPROM_MIRROR_IP_ADDR + i, mirrorEnabled ? mirrorIp[i] : 0);
    }
}

static void setMirror(const char *ipText) {
    IPAddress ip;
    if (ip.fromString(ipText)) {
        mirrorIp = ip;
        mirrorEnabled = true;
        mirrorSuspended = false;
        mirrorSlowCount = 0;
        saveMirror();
        Serial.print(F("mirror -> "));
        Serial.println(mirrorIp);
    } else {
        Serial.println(F("bad mirror ip"));
    }
}

static void clearMirror() {
    mirrorEnabled = false;
    saveMirror();
    Serial.println(F("mirror off"));
}

// ---------------------------------------------------------------------------
// Ethernet
// ---------------------------------------------------------------------------
static void hardResetW5100() {
    digitalWrite(ethResetPin, LOW);
    delay(50);
    digitalWrite(ethResetPin, HIGH);
    delay(200);
}

static void beginStatic() {
    Ethernet.begin(mac, deviceIp, GATEWAY_IP, GATEWAY_IP, SUBNET_MASK); // (mac, ip, dns, gw, mask)
}

static bool initEthernet() {
    hardResetW5100();
    Ethernet.init(w5100CsPin);

    dhcpActive = false;
    if (useDhcp) {
        wdt_reset();                    // DHCP blocks; don't let it trip the watchdog
        if (Ethernet.begin(mac, DHCP_TIMEOUT_MS, DHCP_RESPONSE_TIMEOUT_MS) != 0) {
            dhcpActive = true;
        }
        wdt_reset();
        if (!dhcpActive) {
            Serial.println(F("DHCP failed - falling back to the static address"));
            beginStatic();
        }
    } else {
        beginStatic();
    }

    if (Ethernet.hardwareStatus() == EthernetNoHardware) {
        return false;
    }
    Serial.print(F("ip="));
    Serial.print(Ethernet.localIP());
    Serial.println(dhcpActive ? F(" (dhcp)") : F(" (static)"));
    udpRecv.begin(UDP_LISTEN_PORT);
    udpSend.begin(UDP_SOURCE_PORT);
    return true;
}

static void reinitEthernet(const __FlashStringHelper *reason) {
    statEthResets++;
    consecutiveTxFail = 0;
    udpRecv.stop();
    udpSend.stop();
    ethUp = initEthernet();
    Serial.print(F("eth re-init ("));
    Serial.print(reason);
    Serial.print(F("): "));
    Serial.println(ethUp ? F("ok") : F("FAILED"));
}

// ---------------------------------------------------------------------------
// Sending
// ---------------------------------------------------------------------------
static void sendRaw(const char *msg, uint8_t len) {
    if (!ethUp) return;
    bool ok = udpSend.beginPacket(UDP_TARGET_IP, UDP_TARGET_PORT) &&
              (udpSend.write((const uint8_t *)msg, len) == len) &&
              udpSend.endPacket();
    if (ok) {
        statTxPackets++;
        consecutiveTxFail = 0;
    } else {
        statTxFailures++;
        if (++consecutiveTxFail >= TX_FAIL_LIMIT) {
            reinitEthernet(F("tx failures"));
        }
    }
    // The mirror is telemetry and is allowed to fail; the broadcast above is not.
    // See MIRROR_SLOW_MS in config.h for why this is timed.
    if (!mirrorEnabled || !ethUp) return;
    unsigned long started = millis();
    if (mirrorSuspended) {
        if (started - mirrorSuspendedMs < MIRROR_RETRY_MS) return;
        mirrorSuspended = false;                     // probe once
        mirrorSlowCount = MIRROR_SLOW_LIMIT - 1;     // one slow probe re-suspends
    }
    udpSend.beginPacket(mirrorIp, UDP_TARGET_PORT);
    udpSend.write((const uint8_t *)msg, len);
    udpSend.endPacket();
    if (millis() - started < MIRROR_SLOW_MS) {
        mirrorSlowCount = 0;
        return;
    }
    if (++mirrorSlowCount >= MIRROR_SLOW_LIMIT) {
        mirrorSuspended = true;
        mirrorSuspendedMs = millis();
        mirrorSlowCount = 0;
        statMirrorSuspends++;
        Serial.println(F("mirror suspended - the unicast was stalling the loop"));
    }
}

// build "railN <payload>" and send it `repeat` times
static void sendMsg(const char *payload, uint8_t repeat) {
    char buf[112];                      // must fit the longest stats line
    uint8_t len = (uint8_t)snprintf(buf, sizeof(buf), "%s %s", railPrefix, payload);
    if (len >= sizeof(buf)) len = sizeof(buf) - 1;
    for (uint8_t r = 0; r < repeat; r++) {
        sendRaw(buf, len);
    }
    if (verbose) {
        Serial.print(F("TX "));
        Serial.println(buf);
    }
}

// Relay states as a bitmap, e.g. "relays 001000000000". Loxone ignores this;
// it exists so Home Assistant can show real relay state instead of assuming
// its own commands took effect.
static void sendRelayState(uint8_t repeat) {
    char payload[8 + NUM_RELAYS + 1];
    strcpy(payload, "relays ");
    for (uint8_t i = 0; i < NUM_RELAYS; i++) {
        payload[7 + i] = relayState[i] ? '1' : '0';
    }
    payload[7 + NUM_RELAYS] = '\0';
    sendMsg(payload, repeat);
}

static void sendInputState(uint8_t idx, uint8_t repeat) {
    char payload[16];
    snprintf(payload, sizeof(payload), "di%u %u", (unsigned)(idx + 1), (unsigned)inputs[idx].stable);
    sendMsg(payload, repeat);
}

// ---------------------------------------------------------------------------
// Input scanning with integrator debounce
// ---------------------------------------------------------------------------
static void scanInputs(unsigned long now) {
    unsigned long elapsed = now - lastScanMs;
    if (elapsed == 0) return;
    lastScanMs = now;
    if (elapsed > 50) elapsed = 50;     // sanity cap after any unexpected stall

    for (uint8_t i = 0; i < NUM_DIG_INPUTS; i++) {
        uint8_t raw = (digitalRead(inputPins[i]) == LOW) ? 1 : 0;  // active low
        DebouncedInput &in = inputs[i];

        if (raw == in.stable) {
            in.candidate = raw;         // flicker back before commit: start over
            in.holdMs = 0;
        } else if (raw == in.candidate) {
            uint16_t held = (uint16_t)in.holdMs + elapsed;
            if (held >= DEBOUNCE_MS) {
                in.stable = raw;
                in.holdMs = 0;
                if (bootSyncDone) {
                    statEvents++;
                    sendInputState(i, EVENT_REPEAT);
                }
            } else {
                in.holdMs = (uint8_t)held;
            }
        } else {
            in.candidate = raw;
            in.holdMs = (uint8_t)((elapsed > DEBOUNCE_MS) ? DEBOUNCE_MS - 1 : elapsed);
        }
    }
}

// ---------------------------------------------------------------------------
// Periodic full-state refresh (also used for the boot-time initial sync)
// ---------------------------------------------------------------------------
static void runRefresh(unsigned long now) {
    if (refreshChannel < 0) {
        if (now - lastRefreshStartMs >= REFRESH_MS) {
            lastRefreshStartMs = now;
            refreshChannel = 0;
            char payload[20];
            snprintf(payload, sizeof(payload), "alive %lu", (unsigned long)uptimeSec);
            sendMsg(payload, 1);
            sendRelayState(1);
        }
        return;
    }
    if (now - lastRefreshStepMs < REFRESH_STAGGER_MS) return;
    lastRefreshStepMs = now;
    sendInputState((uint8_t)refreshChannel, 1);
    refreshChannel++;
    if (refreshChannel >= NUM_DIG_INPUTS) refreshChannel = -1;
}

// ---------------------------------------------------------------------------
// Command handling ("railN doX on|off", "railN rst")
// ---------------------------------------------------------------------------
static void sendRelayState(uint8_t repeat);

static void setRelay(uint8_t num, uint8_t on) {   // num is 1-based
    if (num < 1 || num > NUM_RELAYS) return;
    relayState[num - 1] = on;
    digitalWrite(relayPins[num - 1], on ? HIGH : LOW);
    if (bootSyncDone) sendRelayState(EVENT_REPEAT);
    if (verbose) {
        Serial.print(F("relay "));
        Serial.print(num);
        Serial.println(on ? F(" on") : F(" off"));
    }
}

static void handleCommand(char *cmd) {
    // cmd is the payload after "railN " with whitespace trimmed
    if (strcmp(cmd, "rst") == 0) {
        Serial.println(F("reset by command"));
        Serial.flush();
        resetReason = 'C';              // so the restart isn't reported as a hang
        resetFunc();
    }
    if (strncmp(cmd, "mirror ", 7) == 0) {
        statRxCommands++;
        if (strcmp(cmd + 7, "off") == 0) clearMirror();
        else setMirror(cmd + 7);
        return;
    }
    // accept both the stock 1.3 dialect "do" and the 2.x dialect "ro"
    if ((cmd[0] == 'd' || cmd[0] == 'r') && cmd[1] == 'o' && isdigit(cmd[2])) {
        char *end;
        long num = strtol(cmd + 2, &end, 10);
        while (*end == ' ') end++;
        if (num >= 1 && num <= NUM_RELAYS) {
            if (strcmp(end, "on") == 0) { statRxCommands++; setRelay((uint8_t)num, 1); return; }
            if (strcmp(end, "off") == 0) { statRxCommands++; setRelay((uint8_t)num, 0); return; }
        }
    }
    statRxIgnored++;
}

static void processIncoming() {
    if (!ethUp) return;
    for (uint8_t n = 0; n < 4; n++) {           // drain a few packets per pass
        int size = udpRecv.parsePacket();
        if (size <= 0) return;
        char buf[64];
        int len = udpRecv.read(buf, sizeof(buf) - 1);
        if (len <= 0) continue;
        buf[len] = '\0';
        if (verbose) {
            Serial.print(F("RX "));
            Serial.println(buf);
        }
        // must start with our exact prefix followed by a space
        if (strncmp(buf, railPrefix, railPrefixLen) != 0 || buf[railPrefixLen] != ' ') {
            statRxIgnored++;
            continue;
        }
        char *payload = buf + railPrefixLen + 1;
        while (*payload == ' ') payload++;
        char *tail = payload + strlen(payload);
        while (tail > payload && (tail[-1] == ' ' || tail[-1] == '\n' || tail[-1] == '\r')) *--tail = '\0';
        handleCommand(payload);
    }
}

// ---------------------------------------------------------------------------
// Telemetry
// ---------------------------------------------------------------------------
static int freeRam();

static void sendBootMsg() {
    IPAddress ip = Ethernet.localIP();
    char payload[64];
    snprintf(payload, sizeof(payload),
             "boot " FW_VERSION " cause=%c ip=%u.%u.%u.%u net=%s",
             resetCause, ip[0], ip[1], ip[2], ip[3], dhcpActive ? "dhcp" : "static");
    sendMsg(payload, EVENT_REPEAT);
}

static void sendStats() {
    char payload[96];
    snprintf(payload, sizeof(payload),
             "stats up=%lu tx=%lu txf=%lu ev=%lu rx=%lu rst=%lu ram=%d msus=%lu",
             (unsigned long)uptimeSec, statTxPackets, statTxFailures, statEvents,
             statRxCommands, statEthResets, freeRam(), statMirrorSuspends);
    sendMsg(payload, 1);
}

// ---------------------------------------------------------------------------
// Serial console
// ---------------------------------------------------------------------------
static int freeRam() {
    extern int __heap_start, *__brkval;
    int v;
    return (int)&v - (__brkval == 0 ? (int)&__heap_start : (int)__brkval);
}

static void printStatus() {
    Serial.print(F(FW_NAME " " FW_VERSION " addr="));
    Serial.print(boardAddress);
    Serial.print(F(" ip="));
    Serial.print(deviceIp);
    Serial.print(F(" eth="));
    Serial.println(ethUp ? F("up") : F("DOWN"));
    Serial.print(F("uptime_s="));
    Serial.print(uptimeSec);
    Serial.print(F(" free_ram="));
    Serial.println(freeRam());
    Serial.print(F("tx="));
    Serial.print(statTxPackets);
    Serial.print(F(" tx_fail="));
    Serial.print(statTxFailures);
    Serial.print(F(" events="));
    Serial.print(statEvents);
    Serial.print(F(" rx_cmd="));
    Serial.print(statRxCommands);
    Serial.print(F(" rx_ign="));
    Serial.print(statRxIgnored);
    Serial.print(F(" eth_resets="));
    Serial.println(statEthResets);
    Serial.print(F("inputs="));
    for (uint8_t i = 0; i < NUM_DIG_INPUTS; i++) Serial.print(inputs[i].stable);
    Serial.println();
    Serial.print(F("relays="));
    for (uint8_t i = 0; i < NUM_RELAYS; i++) Serial.print(relayState[i]);
    Serial.println();
    Serial.print(F("mirror="));
    if (!mirrorEnabled) Serial.println(F("off"));
    else {
        Serial.print(mirrorIp);
        Serial.println(mirrorSuspended ? F(" (SUSPENDED - unreachable)") : F(""));
    }
}

static void handleSerialLine(char *line) {
    if (line[0] == 's' && line[1] == '\0') { printStatus(); return; }
    if (line[0] == 'v' && line[1] == '\0') {
        verbose = !verbose;
        Serial.println(verbose ? F("verbose on") : F("verbose off"));
        return;
    }
    if (line[0] == 'R' && line[1] == '\0') {
        refreshChannel = 0;             // force a full state resend now
        Serial.println(F("refresh forced"));
        return;
    }
    if (line[0] == 'm' && line[1] == ' ') {
        setMirror(line + 2);
        return;
    }
    if (line[0] == 'M' && line[1] == '\0') {
        clearMirror();
        return;
    }
    if (line[0] == 'W' && line[1] == '\0') {
        Serial.println(F("hanging on purpose - watchdog should reboot in ~8s"));
        Serial.flush();
        while (true) {}                 // bench test of WDT recovery ONLY
    }
    Serial.println(F("commands: s=status v=verbose R=resend-all m <ip>=mirror M=mirror-off W=wdt-test"));
}

static void pollSerial() {
    static char line[24];
    static uint8_t pos = 0;
    while (Serial.available()) {
        char c = (char)Serial.read();
        if (c == '\n' || c == '\r') {
            if (pos > 0) {
                line[pos] = '\0';
                pos = 0;
                handleSerialLine(line);
            }
        } else if (pos < sizeof(line) - 1) {
            line[pos++] = c;
        }
    }
}

// ---------------------------------------------------------------------------
// Status LED: slow heartbeat = healthy, fast = ethernet down
// ---------------------------------------------------------------------------
static void blinkLed(unsigned long now) {
    unsigned long period = ethUp ? 1000UL : 150UL;
    if (now - lastBlinkMs >= period) {
        lastBlinkMs = now;
        digitalWrite(ledPin, !digitalRead(ledPin));
    }
}

// ---------------------------------------------------------------------------
// DIP switches
// ---------------------------------------------------------------------------
static uint8_t readDipSwitches() {
    uint8_t value = 0;
    for (uint8_t i = 0; i < 4; i++) {
        if (!digitalRead(dipSwitchPins[i])) value |= (1 << i);   // active low
    }
    return value;
}

// Runs one watchdog period after the main loop stops kicking, which only
// happens if the firmware has hung. Records the reason, then resets on a 15 ms
// timeout instead of waiting out a second full period - recovery still takes
// about eight seconds rather than sixteen.
ISR(WDT_vect) {
    resetMagic = RESET_MAGIC;
    resetReason = 'W';
    wdt_enable(WDTO_15MS);
    while (true) {}
}

// Interrupt-then-reset mode. A plain wdt_enable() resets the chip without ever
// running a line of our code, which leaves no way to record that it hung.
static void wdtEnableRecording() {
    cli();
    wdt_reset();
    WDTCSR |= _BV(WDCE) | _BV(WDE);
    WDTCSR = _BV(WDIE) | _BV(WDE) | _BV(WDP3) | _BV(WDP0);   // 8 s
    sei();
}

// ---------------------------------------------------------------------------
void setup() {
    // Resolve why we restarted before anything can overwrite the evidence.
    //   P = power-on: SRAM did not survive, so no reason came across
    //   W = watchdog   C = commanded by "rst"   E = external, i.e. reset button
    if (resetMagic == RESET_MAGIC) {
        resetCause = (resetReason == 'W' || resetReason == 'C') ? resetReason : 'E';
    } else {
        resetCause = 'P';
    }
    resetMagic = RESET_MAGIC;
    resetReason = 'E';

    MCUSR = 0;
    wdt_disable();
    loadMirror();

    Serial.begin(SERIAL_BAUD);
    Serial.println(F(FW_NAME " " FW_VERSION " (" __DATE__ " " __TIME__ ")"));

    pinMode(spiSsPin, OUTPUT);
    digitalWrite(spiSsPin, HIGH);
    pinMode(w5100CsPin, OUTPUT);
    digitalWrite(w5100CsPin, HIGH);
    pinMode(ethResetPin, OUTPUT);
    digitalWrite(ethResetPin, HIGH);

    pinMode(rs485TxEnablePin, OUTPUT);
    digitalWrite(rs485TxEnablePin, LOW);

    pinMode(ledPin, OUTPUT);
    digitalWrite(ledPin, LOW);

    for (uint8_t i = 0; i < NUM_DIG_INPUTS; i++) {
        pinMode(inputPins[i], INPUT_PULLUP);
        inputs[i].stable = 0;
        inputs[i].candidate = 0;
        inputs[i].holdMs = 0;
    }
    for (uint8_t i = 0; i < NUM_RELAYS; i++) {
        pinMode(relayPins[i], OUTPUT);
        digitalWrite(relayPins[i], LOW);
        relayState[i] = 0;
    }

    for (uint8_t i = 0; i < 4; i++) {
        pinMode(dipSwitchPins[i], INPUT);
    }
    const uint8_t dip = readDipSwitches();               // read once, at boot
    boardAddress = dip & 0x07;                           // DIP 1-3 = address 0-7
    useDhcp = (dip & 0x08) != 0;                         // DIP 4 ON = DHCP
    snprintf(railPrefix, sizeof(railPrefix), "rail%u", (unsigned)boardAddress);
    railPrefixLen = (uint8_t)strlen(railPrefix);
    mac[5] = 0xED + boardAddress;
    deviceIp = IPAddress(IP_OCTET1, IP_OCTET2, IP_OCTET3, IP_BASE_LAST_OCTET + boardAddress);

    Serial.print(F("addr="));
    Serial.print(boardAddress);
    Serial.print(F(" prefix="));
    Serial.print(railPrefix);
    Serial.print(F(" ip="));
    Serial.print(deviceIp);
    Serial.println(useDhcp ? F(" (dhcp requested)") : F(" (static)"));

    ethUp = initEthernet();
    Serial.print(F("ethernet: "));
    Serial.println(ethUp ? F("up") : F("NOT DETECTED"));

    bootMs = millis();
    lastScanMs = bootMs;
    lastRefreshStartMs = bootMs;        // first periodic refresh after REFRESH_MS
    lastEthRetryMs = bootMs;
    lastSecMs = bootMs;

    wdtEnableRecording();
}

void loop() {
    wdt_reset();
    unsigned long now = millis();

    while (now - lastSecMs >= 1000UL) {   // catches up if a pass ever runs long
        lastSecMs += 1000UL;
        uptimeSec++;
    }

    scanInputs(now);

    if (!bootSyncDone && now - bootMs >= BOOT_SETTLE_MS) {
        bootSyncDone = true;
        refreshChannel = 0;             // announce the settled state of every input
        lastRefreshStartMs = now;
    }

    if (bootSyncDone && !bootMsgSent) {
        bootMsgSent = true;
        sendBootMsg();
    }

    if (bootSyncDone) runRefresh(now);

    if (bootSyncDone && now - lastStatsMs >= STATS_MS) {
        lastStatsMs = now;
        sendStats();
    }
    processIncoming();
    pollSerial();
    blinkLed(now);

    // Renewing the lease matters: without it another device can be handed our
    // address once it expires.
    if (dhcpActive && now - lastMaintainMs >= DHCP_MAINTAIN_MS) {
        lastMaintainMs = now;
        Ethernet.maintain();
    }

    if (!ethUp && now - lastEthRetryMs >= ETH_RETRY_MS) {
        lastEthRetryMs = now;
        reinitEthernet(F("retry"));
    }
}
