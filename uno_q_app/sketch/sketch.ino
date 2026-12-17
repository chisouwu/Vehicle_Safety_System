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
//   "temp"       celsius(float)                  (DHT11 on D5, or a Modulino Thermo)
//   "imu_ok"     ok(int 0/1)                     (once at boot)
//
// Functions Linux can call (Bridge.provide_safe):
//   "set_buzzer" pattern(String): "off" | "chirp" | "countdown" | "alarm"
//   "set_led"    name(String), on(int 0/1):  name "status" | "alert"

#include <Arduino_RouterBridge.h>
#include <Arduino_Modulino.h>
#include <TinyGPSPlus.h>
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

ModulinoMovement imu;
ModulinoThermo thermo;
TinyGPSPlus gps;
bool imuOk = false;
bool thermoOk = false;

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
  if (!imu.update()) return;

  float ax = imu.getX(), ay = imu.getY(), az = imu.getZ();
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
unsigned long lastGpsAt = 0;

void pollGps(unsigned long now) {
  while (Serial1.available()) gps.encode(Serial1.read());
  if ((now - lastGpsAt) < GPS_PERIOD_MS) return;
  lastGpsAt = now;
  bool fix = gps.location.isValid() && gps.location.age() < 5000;
  Bridge.notify("gps", fix ? 1 : 0,
                fix ? gps.location.lat() : 0.0,
                fix ? gps.location.lng() : 0.0,
                gps.speed.isValid() ? gps.speed.kmph() : 0.0,
                gps.satellites.isValid() ? (int)gps.satellites.value() : 0);
}

// ---------------- Temperature: DHT11 (or a Modulino Thermo if one is found) ----------------
// Hand-written DHT11 reader. The common DHT libraries are unreliable on the
// UNO Q's Zephyr core (forum reports of NaN readings), so this one only uses
// micros() and checks the checksum; a bad read is simply skipped and retried
// on the next period. Interrupts are left on so the Bridge never loses data.
unsigned long lastTempAt = 0;
int dhtFailStreak = 0;

// Waits while the pin is at `level`; returns how long that took (us), or -1 on timeout.
static long dhtWhile(int level, unsigned long timeoutUs) {
  unsigned long t0 = micros();
  while (digitalRead(PIN_DHT) == level) {
    if ((micros() - t0) > timeoutUs) return -1;
  }
  return (long)(micros() - t0);
}

// Returns true and fills celsius on a good read.
bool readDht11(float& celsius) {
  uint8_t data[5] = {0, 0, 0, 0, 0};
  pinMode(PIN_DHT, OUTPUT);
  digitalWrite(PIN_DHT, LOW);
  delay(20);                          // start signal: >= 18 ms low
  pinMode(PIN_DHT, INPUT_PULLUP);
  if (dhtWhile(HIGH, 200) < 0) return false;   // sensor pulls low
  if (dhtWhile(LOW, 200) < 0) return false;    // ~80 us low
  if (dhtWhile(HIGH, 200) < 0) return false;   // ~80 us high
  for (int i = 0; i < 40; i++) {
    if (dhtWhile(LOW, 200) < 0) return false;  // ~50 us low before each bit
    long high = dhtWhile(HIGH, 200);           // ~27 us = 0, ~70 us = 1
    if (high < 0) return false;
    data[i / 8] <<= 1;
    if (high > 45) data[i / 8] |= 1;
  }
  if ((uint8_t)(data[0] + data[1] + data[2] + data[3]) != data[4]) return false;
  celsius = data[2] + (data[3] & 0x0F) * 0.1f;
  if (data[3] & 0x80) celsius = -celsius;
  return celsius > -20 && celsius < 80;        // DHT11 range sanity check
}

void pollTemp(unsigned long now) {
  if ((now - lastTempAt) < TEMP_PERIOD_MS) return;  // DHT11 needs >= 1 s between reads
  lastTempAt = now;
  float c = NAN;
  if (thermoOk) {
    c = thermo.getTemperature();
  } else if (dhtFailStreak < 20) {     // stop trying if no DHT11 is wired
    if (readDht11(c)) dhtFailStreak = 0;
    else { dhtFailStreak++; c = NAN; }
  }
  if (!isnan(c)) Bridge.notify("temp", c);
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

  Modulino.begin();     // Qwiic connector = Wire1 on the UNO Q
  imuOk = imu.begin();
  thermoOk = thermo.begin();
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
  updateBuzzer(now);
}
