"""Webcam LED Demo - Linux side.

Grabs a webcam frame, counts people with YOLO11n (ONNX), and sends the count
to the MCU sketch, which shows it on the onboard LEDs and LED matrix.
Every step is logged to the App Lab console so problems are easy to spot.
"""
import platform
import time
from pathlib import Path

import cv2
import onnxruntime
from arduino.app_utils import App, Bridge

from detector import PersonDetector, find_camera, read_frame

HERE = Path(__file__).resolve().parent
CAMERA_INDEX = "auto"     # tries /dev/videoN in order (on the UNO Q the webcam is often video2+)
CONF_THRESHOLD = 0.35
PERIOD_S = 0.5            # how often to run detection
READ_FAILS_BEFORE_REOPEN = 3

started = time.monotonic()
cap = None
read_fails = 0
frames = 0


def log(msg):
    # flush=True so lines show up in the App Lab console right away
    print(f"[{time.monotonic() - started:7.1f}s] {msg}", flush=True)


log(f"Webcam LED Demo starting: python {platform.python_version()}, "
    f"opencv {cv2.__version__}, onnxruntime {onnxruntime.__version__}, {platform.machine()}")
detector = PersonDetector(HERE / "models" / "yolo11n_320.onnx", imgsz=320, conf=CONF_THRESHOLD)
log("model loaded")


def send(people):
    # notify = fire-and-forget, so a slow MCU reply can never freeze this loop
    try:
        Bridge.notify("show_people", people)
    except Exception as e:
        log(f"MCU notify failed: {e!r}")


def loop():
    global cap, read_fails, frames
    if cap is None:
        idx, cap = find_camera(CAMERA_INDEX, log=log)
        if cap is None:
            log("no working camera found, retrying in 2 s (LED4 stays red)")
            time.sleep(2)
            return
        read_fails = 0

    ok, frame = read_frame(cap)
    if not ok:
        read_fails += 1
        log(f"camera read failed ({read_fails}/{READ_FAILS_BEFORE_REOPEN})")
        if read_fails >= READ_FAILS_BEFORE_REOPEN:
            log("reopening camera")
            cap.release()
            cap = None
        time.sleep(0.5)
        return
    read_fails = 0

    t0 = time.perf_counter()
    people = len(detector.detect(frame))
    ms = (time.perf_counter() - t0) * 1000
    frames += 1
    log(f"frame {frames}: people={people}  inference={ms:.0f} ms")
    send(people)
    time.sleep(PERIOD_S)


App.run(user_loop=loop)
