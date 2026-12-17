# Webcam LED Demo (starter app)

A small App Lab app for getting comfortable with putting code on the UNO Q
before you run the full `uno_q_app/`. You need only the board, the C920, and a
powered USB-C hub.

| Onboard light | Meaning |
|---|---|
| **LED3** green | Camera sees nobody |
| **LED3** red | Camera sees a person |
| **LED4** blue blink | A new result just arrived from the Linux side (about 2 per second) |
| **LED4** red | No result for 3 s: Python isn't running or the camera isn't found |
| **LED matrix** | Number of people (0–9). A single dot means it's waiting for the first result |

## What runs where

- `sketch/sketch.ino` runs on the **STM32 MCU**. It provides one function,
  `show_people(count)`, and drives the LEDs. The onboard RGB LEDs are active LOW,
  so `digitalWrite(LED3_G, LOW)` turns green **on**.
- `python/main.py` runs on the **Linux side**. Its loop grabs a frame, runs
  YOLO11n (`detector.py`, the same ONNX detector as `uno_q_app`), prints
  `people=N inference=XX ms`, and sends `Bridge.notify("show_people", N)`.

The Bridge is how the two halves talk. Python sends a message naming a function, and the
sketch registered that name with `Bridge.provide_safe(...)`.

## Getting it onto the board

1. Install **Arduino App Lab** on your laptop and connect to the UNO Q (USB-C the
   first time, then you can use Wi-Fi). Let it update the board.
2. Copy this whole folder into the board's apps folder. For example, from the repo root:
   `scp -r webcam_led_demo arduino@<board-name>.local:~/ArduinoApps/`.
   It should then appear under *My Apps* in App Lab. You can also create a new app in App Lab
   and paste in `sketch.ino`, `main.py`, `detector.py`, `requirements.txt` and the `models/` folder.
3. Plug the C920 into the powered USB-C hub, and connect the hub to the board.
   Since the board's only USB-C port is now taken, connect App Lab over Wi-Fi.
4. Press **Run**. The first run takes a few minutes because it installs
   `onnxruntime` and OpenCV from `requirements.txt`. Watch the console for `camera opened: /dev/videoN`.

## Things to try

- Change the LED colors in `loop()` of the sketch and re-run. This is the fastest way to see a sketch change land.
- Change `CONF_THRESHOLD` or `PERIOD_S` in `main.py` and watch the inference time and how quickly the LEDs react.
- Note the `inference=` time the console prints on the board. It tells you how fast the full system's detector will run.

## If something doesn't work

**Seeing the Python output without App Lab.** Over SSH (`ssh arduino@<board-ip>`):

```
arduino-app-cli app list                                # find the app's name, e.g. user:webcam-led-demo
arduino-app-cli app start user:webcam-led-demo
arduino-app-cli app logs user:webcam-led-demo --follow  # Ctrl+C to stop watching
arduino-app-cli app stop user:webcam-led-demo
```

- **LED4 stays red:** read the logs. Every camera the app tries is listed with its name. On the UNO Q,
  `/dev/video0`–`video4` are Qualcomm hardware blocks (`ope_*`, `qcom-venus-*`) and are skipped.
  The C920 is usually `video5`. `ls /dev/v4l/by-id/` lists only real cameras.
- **`ERROR in loop:` with a traceback:** send it over. The app keeps running after an error.
- **App Lab can't find the board over Wi-Fi but `ping` works:** check
  `arduino-app-cli system network-mode status`. If it says `disabled`, run
  `arduino-app-cli system network-mode enable`. It asks for the board password.
- **The sketch fails to build on a library:** remove the `libraries:` lines in
  `sketch/sketch.yaml` and let App Lab add them back.
