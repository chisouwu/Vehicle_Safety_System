// Vehicle Safety System - MCU side (STM32U585 on the Arduino UNO Q)
//
// The MCU does the real-time I/O and reports events to the Linux side over
// the Bridge. The Linux side (python/main.py) owns the decisions: which mode
// is active, when to send a Blynk alert, and which buzzer pattern to play.
//
// The one exception is the panic button long-press: the MCU starts the loud
// alarm itself, immediately, so it still works if Linux is busy or crashed.
//
// Events sent to Linux (Bridge.notify):
//   "gps"        fix(int 0/1), lat, lon, speed_kmh, sats
//   "ignition"   on(int 0/1)                     (on change + every 5 s)
//   "button"     name(String), kind(String)      name: "end_trip" | "panic"
//                                                kind: "press" | "hold"
//   "crash"      kind(String), peak_g(float)     kind: "impact" | "rollover"
//   "temp"       celsius(float)                  (DHT11 on D5)
//   "imu_ok"     ok(int 0/1)                     (once at boot)
//   "diag"       text(String)                    (every 5 s: GPS + DHT11 health)
//
// Functions Linux can call (Bridge.provide_safe):
//   "set_buzzer" pattern(String): "off" | "chirp" | "countdown" | "alarm"
//   "set_led"    name(String), on(int 0/1):  name "status" | "alert"

#include <Arduino_RouterBridge.h>
#include <Wire.h>
#include <Arduino_LSM6DSOX.h>   // the IMU chip on the Modulino Movement
#include <math.h>

// ---------------- Pins (see README wiring table) ----------------
const int PIN_END_TRIP = 2;   // momentary button to GND (INPUT_PULLUP)
const int PIN_PANIC    = 4;   // concealed momentary button to GND
const int PIN_IGNITION = 7;   // toggle switch to GND: closed = car ON
const int PIN_BUZZER   = 6;   // to NPN transistor base via 1k (active buzzer)
const int PIN_LED_OK   = 8;   // green status LED via 220R
const int PIN_LED_ALERT = 9;  // red alert LED via 220R
const int PIN_DHT      = 5;   // DHT11 data (powered from 3.3V, 10k pull-up to 3.3V)
// GPS: GT-U7 TX -> D0 (Serial1 RX). GPS RX is left unconnected on purpose:
// the Zephyr boot log is printed on D1 at every MCU reset.

// ---------------- Tuning ----------------
const unsigned long DEBOUNCE_MS   = 30;
const unsigned long HOLD_MS       = 2000;  // long press threshold
const float CRASH_G               = 2.5;   // |a| threshold (g). Sensor is +/-4 g.
const unsigned long CRASH_REARM_MS = 5000; // ignore further impacts for 5 s
const float ROLLOVER_DEG          = 60.0;  // tilt from the mounted "up" axis
const unsigned long ROLLOVER_MS   = 1500;  // tilt must last this long
const unsigned long IMU_PERIOD_MS = 10;    // ~100 Hz (IMU runs at 104 Hz)
const unsigned long GPS_PERIOD_MS = 1000;
const unsigned long TEMP_PERIOD_MS = 5000;
const unsigned long IGN_PERIOD_MS = 5000;

// Modulino Movement = an LSM6DSOX at I2C address 0x6A on the Qwiic bus (Wire1).
// Driving the chip directly avoids the Arduino_Modulino library, which pulls
// in drivers for every Modulino (and failed to build in App Lab).
LSM6DSOXClass imu(Wire1, 0x6A);
bool imuOk = false;

// ---------------- Buttons ----------------
struct Button {
  int pin;
  const char* name;
  bool stable;          // debounced level (true = pressed)
  bool lastRaw;
  unsigned long lastChange;
  unsigned long pressedAt;
  bool holdSent;
};

Button btnEnd   = {PIN_END_TRIP, "end_trip", false, false, 0, 0, false};
Button btnPanic = {PIN_PANIC,    "panic",    false, false, 0, 0, false};

// ---------------- Buzzer ----------------
enum BuzzerPattern { BZ_OFF, BZ_CHIRP, BZ_COUNTDOWN, BZ_ALARM };
volatile BuzzerPattern buzzer = BZ_OFF;
unsigned long buzzerStart = 0;
volatile bool buzzerChanged = false;
volatile bool ledAlert = false;

void setBuzzer(BuzzerPattern p) {
  buzzer = p;
  buzzerChanged = true;
}

// Called from Linux. provide_safe runs it in the main loop context.
void rpcSetBuzzer(String pattern) {
  if (pattern == "off") setBuzzer(BZ_OFF);
  else if (pattern == "chirp") setBuzzer(BZ_CHIRP);
  else if (pattern == "countdown") setBuzzer(BZ_COUNTDOWN);
  else if (pattern == "alarm") setBuzzer(BZ_ALARM);
}

void rpcSetLed(String name, int on) {
  if (name == "status") digitalWrite(PIN_LED_OK, on ? HIGH : LOW);
  else if (name == "alert") ledAlert = (on != 0);
}

void updateBuzzer(unsigned long now) {
  if (buzzerChanged) {
    buzzerChanged = false;
    buzzerStart = now;
  }
  unsigned long t = now - buzzerStart;
  bool on = false;
  switch (buzzer) {
    case BZ_OFF:
      on = false;
      break;
    case BZ_CHIRP:  // two short beeps, then off
      on = (t < 80) || (t >= 160 && t < 240);
      if (t >= 240) buzzer = BZ_OFF;
      break;
    case BZ_COUNTDOWN:  // short beep every second
      on = (t % 1000) < 120;
      break;
    case BZ_ALARM:  // fast continuous warble
      on = (t % 400) < 250;
      break;
  }
  digitalWrite(PIN_BUZZER, on ? HIGH : LOW);
  // Alert LED blinks while flagged by Linux or while the alarm sounds.
  bool blink = (now / 250) % 2;
  digitalWrite(PIN_LED_ALERT, ((ledAlert || buzzer == BZ_ALARM) && blink) ? HIGH : LOW);
}

void pollButton(Button& b, unsigned long now) {
  bool raw = (digitalRead(b.pin) == LOW);  // pull-up: pressed = LOW
  if (raw != b.lastRaw) {
    b.lastRaw = raw;
    b.lastChange = now;
  }
  if ((now - b.lastChange) >= DEBOUNCE_MS && raw != b.stable) {
    b.stable = raw;
    if (raw) {
      b.pressedAt = now;
      b.holdSent = false;
    } else if (!b.holdSent) {
      Bridge.notify("button", String(b.name), String("press"));
    }
  }
  if (b.stable && !b.holdSent && (now - b.pressedAt) >= HOLD_MS) {
    b.holdSent = true;
    if (b.pin == PIN_PANIC) setBuzzer(BZ_ALARM);  // local, immediate
    Bridge.notify("button", String(b.name), String("hold"));
  }
}

// ---------------- Ignition ----------------
int ignitionState = -1;
unsigned long ignitionSentAt = 0;

void pollIgnition(unsigned long now) {
  int on = (digitalRead(PIN_IGNITION) == LOW) ? 1 : 0;
  if (on != ignitionState || (now - ignitionSentAt) >= IGN_PERIOD_MS) {
    ignitionState = on;
    ignitionSentAt = now;
    Bridge.notify("ignition", on);
  }
}

// ---------------- Crash detection ----------------
unsigned long lastImuAt = 0;
unsigned long lastCrashAt = 0;
unsigned long tiltSince = 0;
bool rolloverSent = false;
float peakG = 0;

void pollImu(unsigned long now) {
  if (!imuOk || (now - lastImuAt) < IMU_PERIOD_MS) return;
  lastImuAt = now;
  float ax, ay, az;
  if (!imu.accelerationAvailable() || !imu.readAcceleration(ax, ay, az)) return;  // in g, +/-4 g range

  float mag = sqrtf(ax * ax + ay * ay + az * az);

  // Impact: acceleration magnitude spike.
  if (mag >= CRASH_G && (now - lastCrashAt) >= CRASH_REARM_MS) {
    lastCrashAt = now;
    peakG = mag;
    Bridge.notify("crash", String("impact"), mag);
  }

  // Rollover: gravity has moved far from the board's +Z axis for a while.
  // Mount the Modulino flat, label side up. Only trust this at ~1 g (still).
  if (mag > 0.7 && mag < 1.3) {
    float tilt = acosf(fmaxf(-1.0f, fminf(1.0f, az / mag))) * 180.0f / PI;
    if (tilt >= ROLLOVER_DEG) {
      if (tiltSince == 0) tiltSince = now;
      if (!rolloverSent && (now - tiltSince) >= ROLLOVER_MS) {
        rolloverSent = true;
        Bridge.notify("crash", String("rollover"), tilt);
      }
    } else {
      tiltSince = 0;
      rolloverSent = false;
    }
  }
}

// ---------------- GPS ----------------
// Minimal NMEA parser (RMC for position/speed, GGA for satellites) so no GPS
// library is needed. Sentences with a bad checksum are ignored.
unsigned long lastGpsAt = 0;
char nmea[100];
int nmeaLen = 0;
bool gpsFix = false;
double gpsLat = 0, gpsLon = 0;
float gpsKmh = 0;
int gpsSats = 0;
unsigned long gpsFixAt = 0;
unsigned long gpsBytes = 0, gpsSentences = 0, gpsBadSum = 0, gpsRmc = 0;  // diagnostics

static double nmeaCoord(const char* v, const char* hemi) {
  // ddmm.mmmm or dddmm.mmmm -> signed decimal degrees
  if (!*v || !*hemi) return 0;
  double raw = atof(v);
  int deg = (int)(raw / 100);
  double out = deg + (raw - deg * 100) / 60.0;
  return (*hemi == 'S' || *hemi == 'W') ? -out : out;
}

static void handleNmea(char* line) {
  char* star = strchr(line, '*');
  if (line[0] != '$' || !star) return;
  uint8_t sum = 0;
  for (char* p = line + 1; p < star; p++) sum ^= (uint8_t)*p;
  if (sum != (uint8_t)strtol(star + 1, nullptr, 16)) { gpsBadSum++; return; }
  *star = 0;
  gpsSentences++;

  const char* f[20];
  int n = 0;
  f[n++] = line + 1;
  for (char* p = line + 1; *p && n < 20; p++) {
    if (*p == ',') { *p = 0; f[n++] = p + 1; }
  }
  const char* type = f[0] + 2;  // skip talker ID: GPRMC / GNRMC -> RMC
  if (strcmp(type, "RMC") == 0 && n >= 8) {
    gpsRmc++;
    if (f[2][0] == 'A') {
      gpsLat = nmeaCoord(f[3], f[4]);
      gpsLon = nmeaCoord(f[5], f[6]);
      gpsKmh = atof(f[7]) * 1.852f;
      gpsFix = true;
      gpsFixAt = millis();
    } else {
      gpsFix = false;
    }
  } else if (strcmp(type, "GGA") == 0 && n >= 8) {
    gpsSats = atoi(f[7]);
  }
}

void pollGps(unsigned long now) {
  while (Serial1.available()) {
    char c = Serial1.read();
    gpsBytes++;
    if (c == '\n' || c == '\r') {
      if (nmeaLen > 0) {
        nmea[nmeaLen] = 0;
        handleNmea(nmea);
        nmeaLen = 0;
      }
    } else if (nmeaLen < (int)sizeof(nmea) - 1) {
      nmea[nmeaLen++] = c;
    } else {
      nmeaLen = 0;  // overlong line: drop it
    }
  }
  if ((now - lastGpsAt) < GPS_PERIOD_MS) return;
  lastGpsAt = now;
  bool fix = gpsFix && (now - gpsFixAt) < 5000;
  Bridge.notify("gps", fix ? 1 : 0, fix ? gpsLat : 0.0, fix ? gpsLon : 0.0,
                fix ? gpsKmh : 0.0f, gpsSats);
}

// ---------------- Temperature: DHT11 ----------------
// Hand-written DHT11 reader. The common DHT libraries are unreliable on the
// UNO Q's Zephyr core (forum reports of NaN readings). Instead of following
// the handshake step by step (which breaks if pinMode() is slow and the
// sensor's first response pulse is missed), it records the length of every
// HIGH pulse for ~8 ms after the start signal and decodes the LAST 40 of
// them: ~27 us = 0, ~70 us = 1. The checksum rejects any bad read.
// Interrupts stay on so the Bridge never loses data.
unsigned long lastTempAt = 0;
int dhtFailStreak = 0;
int dhtLastPulses = 0;         // diagnostics: HIGH pulses seen in the last read
const char* dhtLastError = "none yet";
float dhtLastC = NAN;

bool readDht11(float& celsius) {
  const int MAXP = 48;
  uint16_t highUs[MAXP];
  int n = 0;

  pinMode(PIN_DHT, OUTPUT);
  digitalWrite(PIN_DHT, LOW);
  delay(20);                           // start signal: >= 18 ms low
  pinMode(PIN_DHT, INPUT_PULLUP);

  unsigned long start = micros();
  int last = digitalRead(PIN_DHT);
  unsigned long riseAt = 0;
  while ((micros() - start) < 8000 && n < MAXP) {
    int v = digitalRead(PIN_DHT);
    if (v != last) {
      unsigned long t = micros();
      if (v == HIGH) riseAt = t;
      else if (riseAt) highUs[n++] = (uint16_t)(t - riseAt);
      last = v;
    }
  }
  dhtLastPulses = n;
  if (n < 40) { dhtLastError = n == 0 ? "no response (wiring/power?)" : "too few pulses"; return false; }

  uint8_t data[5] = {0, 0, 0, 0, 0};
  int first = n - 40;
  for (int i = 0; i < 40; i++) {
    data[i / 8] <<= 1;
    if (highUs[first + i] > 48) data[i / 8] |= 1;
  }
  if ((uint8_t)(data[0] + data[1] + data[2] + data[3]) != data[4]) { dhtLastError = "checksum"; return false; }
  celsius = data[2] + (data[3] & 0x0F) * 0.1f;
  if (data[3] & 0x80) celsius = -celsius;
  if (celsius < -20 || celsius > 80) { dhtLastError = "out of range"; return false; }
  dhtLastError = "ok";
  return true;
}

void pollTemp(unsigned long now) {
  // DHT11 needs >= 1 s between reads; back off to 30 s if it keeps failing
  unsigned long period = dhtFailStreak >= 10 ? 30000 : TEMP_PERIOD_MS;
  if ((now - lastTempAt) < period) return;
  lastTempAt = now;
  float c = NAN;
  if (readDht11(c)) {
    dhtFailStreak = 0;
    dhtLastC = c;
    Bridge.notify("temp", c);
  } else {
    dhtFailStreak++;
  }
}

// ---------------- Diagnostics ----------------
// Every 5 s: what the GPS UART and the DHT11 are doing, so problems show up
// in the Python log ("[diag] ...") without a serial monitor.
unsigned long lastDiagAt = 0;

void sendDiag(unsigned long now) {
  if ((now - lastDiagAt) < 5000) return;
  lastDiagAt = now;
  String msg = "gps bytes=" + String(gpsBytes) + " sentences=" + String(gpsSentences) +
               " badsum=" + String(gpsBadSum) + " rmc=" + String(gpsRmc) +
               " fix=" + String(gpsFix ? 1 : 0) + " sats=" + String(gpsSats) +
               " | dht " + String(dhtLastError) + " pulses=" + String(dhtLastPulses) +
               " fails=" + String(dhtFailStreak);
  Bridge.notify("diag", msg);
}

void setup() {
  pinMode(PIN_END_TRIP, INPUT_PULLUP);
  pinMode(PIN_PANIC, INPUT_PULLUP);
  pinMode(PIN_IGNITION, INPUT_PULLUP);
  pinMode(PIN_BUZZER, OUTPUT);
  pinMode(PIN_LED_OK, OUTPUT);
  pinMode(PIN_LED_ALERT, OUTPUT);
  pinMode(PIN_DHT, INPUT_PULLUP);
  digitalWrite(PIN_BUZZER, LOW);

  Serial1.begin(9600);  // GT-U7 / NEO-6M default baud

  Bridge.begin();
  Bridge.provide_safe("set_buzzer", rpcSetBuzzer);
  Bridge.provide_safe("set_led", rpcSetLed);

  Wire1.begin();        // Qwiic connector = Wire1 on the UNO Q
  Wire1.setClock(100000);
  imuOk = imu.begin();
  Bridge.notify("imu_ok", imuOk ? 1 : 0);

  setBuzzer(BZ_CHIRP);  // boot beep
}

void loop() {
  unsigned long now = millis();
  pollButton(btnEnd, now);
  pollButton(btnPanic, now);
  pollIgnition(now);
  pollImu(now);
  pollGps(now);
  pollTemp(now);
  sendDiag(now);
  updateBuzzer(now);
}
