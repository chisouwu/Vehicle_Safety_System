# Vehicle Safety System: Arduino UNO Q app

ECE 5620 project. This folder is the full UNO Q app (an Arduino App Lab app). The
original person-detection proof of concept stays in `../Detection_Prototyping/`.

```
uno_q_app/
├── app.yaml                  App Lab app manifest
├── sketch/                   MCU side (STM32U585, Zephyr core)
│   ├── sketch.ino            buttons, ignition switch, buzzer, LEDs, GPS, crash detection
│   └── sketch.yaml           board + one library (Arduino_LSM6DSOX); GPS and DHT11 parsing are built in
├── python/                   Linux side (Qualcomm QRB2210, Debian)
│   ├── main.py               App Lab entry point: wires Bridge + camera + Blynk together
│   ├── safety_logic.py       the three modes as one state machine (no hardware imports)
│   ├── detector.py           YOLO11n person detection with onnxruntime + webcam thread
│   ├── blynk_client.py       Blynk.Cloud HTTPS API (events + datastreams), non-blocking
│   ├── config.py             every pin name, threshold and timer in one place
│   ├── requirements.txt
│   └── models/yolo11n_320.onnx
├── tools/
│   ├── export_onnx.py        re-export the model on a laptop
│   └── evaluate_onnx.py      accuracy check on Detection_Prototyping/training
└── tests/                    pytest unit tests for the logic and Blynk client
```

## Architecture

| | MCU (STM32, `sketch/`) | Linux (QRB2210, `python/`) |
|---|---|---|
| Job | Real-time I/O that must never stall | Vision, decisions, networking |
| Inputs | End Trip + Panic buttons (debounce, press vs 2 s hold), ignition switch, GPS NMEA on Serial1, Modulino Movement at ~100 Hz, DHT11 every 5 s | USB webcam (C920) frames |
| Logic | Crash detection: impact (\|a\| ≥ 2.5 g) and rollover (tilt ≥ 60° for 1.5 s). Starts the loud alarm by itself on a panic hold | Mode state machine, presence smoothing, alert text with GPS link |
| Outputs | Buzzer patterns, status/alert LEDs | Blynk events (push notifications) and datastreams |

They talk over the Bridge (Arduino RPC router). The MCU sends `Bridge.notify`
events (`button`, `ignition`, `gps`, `crash`, `temp`). Linux replies with
`set_buzzer` / `set_led`. Linux never calls the MCU from inside a Bridge callback
(that deadlocks); commands are queued and sent from the App loop.

**Why ONNX instead of `ultralytics`:** PyTorch currently crashes on the UNO Q CPU
with "Illegal instruction" ([Arduino forum thread](https://forum.arduino.cc/t/ultralytics-yolo-fails-to-import-with-uno-q/1428488)).
The same `yolo11n.pt` is exported to ONNX once on a laptop and run with
onnxruntime. On the 59 labeled images in `Detection_Prototyping/training` it
scores 86% accuracy / 100% precision / 73% recall at conf 0.35, vs 88% / 100% /
77% for the ultralytics PyTorch run of `inference.py`. Recall is lower than precision
on still photos, but in a live feed `safety_logic` uses the share of frames that
saw a person over a 6 s window, not one frame, so this matters less. Dropping the
threshold to 0.20 gave 90% / 100% / 80%.

## Modes

1. **Unattended person (parked).** Arms 60 s after the ignition switch goes OFF (10 s in demo mode).
   If a person is present in more than half the frames over 6 s, and either the
   cabin is ≥ 30 °C (DHT11) or the person has been
   there for 5 min (20 s in demo mode): alarm + `unattended_person` push. It repeats every
   5 min. The alarm clears when the cabin is empty or the ignition goes ON.
2. **Rideshare passenger.** Press End Trip. After 10 s (5 s in demo mode), if the rear-seat ROI still has
   a person: chirp + `passenger_left` push.
3. **Driver distress.**
   - Panic **short press twice within 5 s** → `panic_silent` push, no sound (two-step verification).
   - Panic **held 2 s** → loud alarm right away (from the MCU) + `panic_urgent` push.
   - **Crash** (impact or rollover while the ignition is ON) → countdown beeps for 15 s
     (10 s in demo mode). Press **any button** to cancel ("I'm OK"). Otherwise you get an alarm + `crash_detected` push.
   - **Hold End Trip 2 s** to silence an alarm.

Every alert includes a Google Maps link to the last GPS fix, or says there is no fix.

`DEMO_MODE = True` in `config.py` shortens all the timers for a class demo.

## Wiring

The UNO Q headers are **3.3 V logic**. D3, A0 and A1 are not 5 V tolerant, so this plan avoids them.

| Part | Connection |
|---|---|
| Modulino Movement | Qwiic cable to the UNO Q Qwiic connector (`Wire1`). The sketch talks to its LSM6DSOX chip (address 0x6A) directly |
| DHT11 temperature sensor | VCC → **3.3V**, GND → GND, DATA → **D5**, 10 kΩ pull-up DATA → 3.3V (most 3-pin DHT11 modules already have it). The sketch reads it with its own small driver because the usual DHT libraries are reported to return NaN on the UNO Q |
| GT-U7 GPS | VCC → 5V, GND → GND, **TX → D0** (Serial1 RX), 9600 baud. Leave GPS RX unconnected: the Zephyr boot log comes out of D1 |
| End Trip button | D2 ↔ GND (internal pull-up) |
| Panic button (concealed) | D4 ↔ GND |
| Ignition switch (toggle) | D7 ↔ GND. Closed = car ON |
| Buzzer (5 V active) | + → 5V, − → NPN collector (2N2222/2N3904), emitter → GND, base → 1 kΩ → D6. Don't drive it straight from the pin: the limit is 20 mA |
| Status LED (green) | D8 → 220 Ω → LED → GND |
| Alert LED (red) | D9 → 220 Ω → LED → GND |
| C920 webcam | The UNO Q has one USB-C port. Use a **powered USB-C hub with PD pass-through** so the board gets power and the camera gets USB at the same time |

Mount the Modulino Movement flat, label side up, so rollover detection reads tilt correctly.

**Sensor range:** the Arduino_LSM6DSOX library sets the IMU to ±4 g, so a real crash
saturates it at 4 g. A 2.5 g threshold works for a desk demo (a sharp tap or
drop). A production version would set ±16 g.

## Blynk setup (Blynk.Cloud, HTTPS device API)

1. In the Blynk Console, create a **Template** (hardware: Other, connection: WiFi).
2. **Datastreams** (Virtual pins): `V0` String status, `V1` Integer people, `V2` Double temp °C,
   `V3` Double latitude, `V4` Double longitude, `V5` Integer ignition 0/1.
3. **Events**, using these exact codes: `unattended_person`, `passenger_left`, `panic_silent`,
   `panic_urgent`, `crash_detected`. In each event's *Notifications* tab, turn on push
   notifications to the device owner, and add emergency contacts as users in your organization.
4. Create a **Device** from the template and copy its **Auth Token**.
5. On the UNO Q, put the token in `python/blynk_token.txt` (git-ignored) or set the
   `BLYNK_AUTH_TOKEN` environment variable. Put your account's **regional server** in
   `python/blynk_server.txt`. It's shown at the bottom right of the Blynk Console; for example, `NY3`
   means `ny3.blynk.cloud`. A token sent to the wrong region gets `Invalid token`.
6. Install the Blynk IoT app on the phone and log in with the same account.

Check the free plan's message/event limits before the demo. With no token set,
alerts are only printed to the App Lab console, which is useful for bench testing.

## Running

1. Copy `uno_q_app/` to the board (App Lab → *My Apps* → import, or into `~/ArduinoApps/`).
2. The sketch needs one library, **Arduino_LSM6DSOX**, listed in `sketch.yaml`. If App Lab can't resolve that version, add it from the *Sketch Libraries* panel. Don't add Arduino_Modulino, TinyGPSPlus or the Bridge's own libraries (MsgPack, Arx*): Modulino pulls in drivers that don't build here, and pinning the Bridge libraries conflicts with the platform.
3. Plug in the webcam before you start the app. Press Run. The console shows `[status] ...` lines and
   `[blynk] EVENT ...` for every alert. The last annotated frame is saved to `debug/last.jpg` for aiming the ROI.

**Fallback if the camera isn't visible inside App Lab's Python container:** this hasn't been
confirmed yet, so check it in week 1. The app scans `/dev/video*` for the first device that returns a frame. It skips the UNO Q's Qualcomm hardware blocks (`/dev/video0`–`video4`: `ope_*`, `qcom-venus-*`), so expect the C920 at video5. Read the Python logs over SSH with `arduino-app-cli app logs <app> --follow`. If `no working camera` repeats, run
`python/main.py` from a venv over SSH while a placeholder App Lab app keeps the
sketch running. Bridge works from there too.

## Tests (laptop)

```
pip install numpy onnxruntime opencv-python-headless requests pytest
pytest uno_q_app/tests                     # 20 tests: all three modes + Blynk client
python uno_q_app/tools/evaluate_onnx.py    # detector accuracy + speed on the sample images
```

## 6-week plan (adapted from the ESP32 proposal)

| Week | Task |
|---|---|
| 1 | UNO Q setup in App Lab, Wi-Fi (campus or hotspot), Blink. Confirm the C920 works from Python (`cv2.VideoCapture`) through the powered hub. Run `evaluate_onnx.py` **on the board** to measure inference time |
| 2 | Wire the buttons, ignition switch, buzzer, LEDs and DHT11 (check `temp` readings in the console). Mount the camera and set `ROI` on the rear seat using `debug/last.jpg`. Mode 1 working with console alerts |
| 3 | GT-U7 on Serial1 (needs a sky view for a first fix; can take minutes outdoors). Modulino Movement crash + rollover tuning. Mode 3 panic (two-step and hold) and crash countdown |
| 4 | Blynk template, events and phone notifications. Mode 2 (End Trip check). Datastreams dashboard |
| 5 | Full integration testing of all three modes in `DEMO_MODE`. Record the demo video |
| 6 | Documentation, final report, presentation |
