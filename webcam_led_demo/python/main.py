"""Webcam LED Demo - Linux side.

Grabs a webcam frame, counts people with YOLO11n (ONNX), and sends the count
to the MCU sketch, which shows it on the onboard LEDs and LED matrix.
Console output shows people count and inference time for each frame.
"""
import time
from pathlib import Path

import cv2
from arduino.app_utils import App, Bridge

from detector import PersonDetector, find_camera

HERE = Path(__file__).resolve().parent
CAMERA_INDEX = "auto"     # tries /dev/video0, 1, 2... (on the UNO Q the webcam is often video2+)
CONF_THRESHOLD = 0.35
PERIOD_S = 0.5            # how often to run detection

detector = PersonDetector(HERE / "models" / "yolo11n_320.onnx", imgsz=320, conf=CONF_THRESHOLD)
cap = None


def loop():
    global cap
    if cap is None:
        idx, cap = find_camera(CAMERA_INDEX)
        if cap is None:
            print(f"no working camera found ({CAMERA_INDEX}), retrying (LED4 stays red)")
            time.sleep(2)
            return
        print(f"camera opened: /dev/video{idx}")

    cap.grab()                     # drop the buffered frame so we see "now"
    ok, frame = cap.read()
    if not ok:
        print("camera read failed, reopening")
        cap.release()
        cap = None
        return

    t0 = time.perf_counter()
    people = len(detector.detect(frame))
    ms = (time.perf_counter() - t0) * 1000
    print(f"people={people}  inference={ms:.0f} ms")

    try:
        Bridge.call("show_people", people)
    except Exception as e:
        print(f"MCU call failed: {e}")
    time.sleep(PERIOD_S)


print("Webcam LED Demo starting")
App.run(user_loop=loop)
