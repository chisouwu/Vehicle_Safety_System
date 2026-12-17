"""Webcam LED Demo - Linux side.

Grabs a webcam frame, counts people with YOLO11n (ONNX), and sends the count
to the MCU sketch, which shows it on the onboard LEDs and LED matrix.
Console output shows people count and inference time for each frame.
"""
import time
from pathlib import Path

import cv2
from arduino.app_utils import App, Bridge

from detector import PersonDetector

HERE = Path(__file__).resolve().parent
CAMERA_INDEX = 0          # first USB camera (/dev/video0)
CONF_THRESHOLD = 0.35
PERIOD_S = 0.5            # how often to run detection

detector = PersonDetector(HERE / "models" / "yolo11n_320.onnx", imgsz=320, conf=CONF_THRESHOLD)
cap = None


def open_camera():
    c = cv2.VideoCapture(CAMERA_INDEX, cv2.CAP_V4L2)
    c.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
    c.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)
    c.set(cv2.CAP_PROP_BUFFERSIZE, 1)
    return c if c.isOpened() else None


def loop():
    global cap
    if cap is None:
        cap = open_camera()
        if cap is None:
            print(f"camera {CAMERA_INDEX} not found, retrying (LED4 stays red)")
            time.sleep(2)
            return
        print("camera opened")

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
