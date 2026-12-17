// Webcam LED Demo - MCU side
//
// A small starter app for getting code onto the UNO Q. The Linux side
// (python/main.py) runs YOLO11n on the webcam and sends show_people(count)
// on this sketch about twice a second. This sketch shows the result:
//
//   LED3 (RGB)     green = nobody in view, red = person in view
//   LED4 (RGB)     blue blink = an update just arrived from Linux
//                  red        = no update for 3 s (Python not running / camera problem)
//   LED matrix     the number of people (0-9, "9" means 9 or more)
//
// The onboard RGB LEDs are active LOW: digitalWrite(pin, LOW) turns them ON.

#include <Arduino_RouterBridge.h>
#include <Arduino_LED_Matrix.h>

Arduino_LED_Matrix matrix;

const unsigned long STALE_MS = 3000;
const unsigned long BLINK_MS = 100;

volatile int people = -1;              // -1 = nothing received yet
volatile unsigned long lastUpdate = 0;
int shownPeople = -2;

// 5x7 digits, one byte per row, low 5 bits used (bit 4 = leftmost column).
const uint8_t DIGITS[10][7] = {
  {0x0E, 0x11, 0x13, 0x15, 0x19, 0x11, 0x0E},  // 0
  {0x04, 0x0C, 0x04, 0x04, 0x04, 0x04, 0x0E},  // 1
  {0x0E, 0x11, 0x01, 0x02, 0x04, 0x08, 0x1F},  // 2
  {0x1F, 0x02, 0x04, 0x02, 0x01, 0x11, 0x0E},  // 3
  {0x02, 0x06, 0x0A, 0x12, 0x1F, 0x02, 0x02},  // 4
  {0x1F, 0x10, 0x1E, 0x01, 0x01, 0x11, 0x0E},  // 5
  {0x06, 0x08, 0x10, 0x1E, 0x11, 0x11, 0x0E},  // 6
  {0x1F, 0x01, 0x02, 0x04, 0x08, 0x08, 0x08},  // 7
  {0x0E, 0x11, 0x11, 0x0E, 0x11, 0x11, 0x0E},  // 8
  {0x0E, 0x11, 0x11, 0x0F, 0x01, 0x02, 0x0C},  // 9
};

uint8_t frame[8][13];

void showNumber(int n) {
  memset(frame, 0, sizeof(frame));
  if (n >= 0) {
    if (n > 9) n = 9;
    for (int row = 0; row < 7; row++) {
      for (int col = 0; col < 5; col++) {
        frame[row][4 + col] = (DIGITS[n][row] >> (4 - col)) & 1;  // centered
      }
    }
  } else {
    frame[3][6] = 1;  // single dot: waiting for the first update
  }
  matrix.renderBitmap(frame, 8, 13);
}

void setRgb(int r, int g, int b, bool red, bool green, bool blue) {
  digitalWrite(r, red ? LOW : HIGH);
  digitalWrite(g, green ? LOW : HIGH);
  digitalWrite(b, blue ? LOW : HIGH);
}

// Called from Python: Bridge.notify("show_people", count)
void showPeople(int count) {
  people = count;
  lastUpdate = millis();
}

void setup() {
  int leds[] = {LED3_R, LED3_G, LED3_B, LED4_R, LED4_G, LED4_B};
  for (int pin : leds) {
    pinMode(pin, OUTPUT);
    digitalWrite(pin, HIGH);  // off
  }
  matrix.begin();
  showNumber(-1);

  Bridge.begin();
  Bridge.provide_safe("show_people", showPeople);
}

void loop() {
  unsigned long now = millis();
  bool stale = (people < 0) || (now - lastUpdate > STALE_MS);

  // LED3: the detection result (off until the first update arrives)
  if (people < 0) setRgb(LED3_R, LED3_G, LED3_B, false, false, false);
  else setRgb(LED3_R, LED3_G, LED3_B, people > 0, people == 0, false);

  // LED4: heartbeat from Linux
  bool blink = !stale && (now - lastUpdate < BLINK_MS);
  setRgb(LED4_R, LED4_G, LED4_B, stale, false, blink);

  // Matrix: only redraw when the number changes
  int p = people;
  if (p != shownPeople) {
    shownPeople = p;
    showNumber(p);
  }
  delay(10);
}
