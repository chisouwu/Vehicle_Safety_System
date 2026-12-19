"""All tunable settings in one place.

DEMO_MODE shortens the timers so each mode can be shown in a class demo
in under a minute. Set it to False for realistic timings.
"""
import os
from pathlib import Path

HERE = Path(__file__).resolve().parent

DEMO_MODE = True

# ---------------- Blynk ----------------
# Token: env var BLYNK_AUTH_TOKEN, or a one-line file python/blynk_token.txt
# (git-ignored).
# Server: Blynk accounts live on a regional server, and a token sent to the
# wrong one is answered with "Invalid token". The region is shown at the
# bottom right of the Blynk Console (e.g. NY3 -> "ny3.blynk.cloud"). Set it in
# env var BLYNK_SERVER or a one-line file python/blynk_server.txt (git-ignored).


def _read_setting(env: str, filename: str, default: str = "") -> str:
    val = os.environ.get(env, "")
    f = HERE / filename
    if not val and f.exists():
        val = f.read_text(encoding="utf-8-sig")  # -sig drops a Windows BOM
    # forgive stray spaces, newlines and quotes around the value
    return val.strip().strip("'\"<>").strip() or default


BLYNK_SERVER = _read_setting("BLYNK_SERVER", "blynk_server.txt", "blynk.cloud") \
    .removeprefix("https://").removeprefix("http://").rstrip("/")


def blynk_token() -> str:
    return _read_setting("BLYNK_AUTH_TOKEN", "blynk_token.txt")


# Event codes. Create events with exactly these codes in the Blynk template
# and turn on push notifications for each one.
EVENT_UNATTENDED = "unattended_person"   # Mode 1
EVENT_PASSENGER = "passenger_left"       # Mode 2
EVENT_PANIC_SILENT = "panic_silent"      # Mode 3, short press (two-step)
EVENT_PANIC_URGENT = "panic_urgent"      # Mode 3, long press
EVENT_CRASH = "crash_detected"           # Mode 3, crash not cancelled

# Datastreams (virtual pins) in the Blynk template.
VPIN_STATUS = "V0"    # String: current state text
VPIN_PEOPLE = "V1"    # Integer: people seen in the rear-seat ROI
VPIN_TEMP = "V2"      # Double: cabin temperature (C) from the DHT11
VPIN_LAT = "V3"       # Double
VPIN_LON = "V4"       # Double
VPIN_IGNITION = "V5"  # Integer 0/1
DATASTREAM_PERIOD_S = 5.0

# ---------------- Camera + detector ----------------
# "auto" finds the real camera: App Lab's $VIDEO_DEVICE, then /dev/v4l/by-id,
# skipping the Qualcomm ope_/venus nodes (the C920 is usually /dev/video5).
CAMERA_INDEX = os.environ.get("CAMERA_INDEX", "auto")
CAMERA_SIZE = (640, 480)
MODEL_PATH = HERE / "models" / "yolo11n_320.onnx"
MODEL_IMGSZ = 320
CONF_THRESHOLD = 0.35        # same as Detection_Prototyping/inference.py
DETECT_PERIOD_S = 0.5        # run the model at most twice a second
# Rear-seat region of interest, normalized (x1, y1, x2, y2).
ROI = (0.0, 0.0, 1.0, 1.0)
# Save the last annotated frame for debugging (debug/last.jpg).
SAVE_DEBUG_FRAME = True

# Presence smoothing: "person present" when at least this fraction of the
# detections in the last PRESENCE_WINDOW_S seconds saw a person.
PRESENCE_WINDOW_S = 6.0
PRESENCE_RATIO = 0.5

# ---------------- Mode 1: unattended person (parked) ----------------
PARK_ARM_DELAY_S = 10 if DEMO_MODE else 60       # after ignition off
HOT_CABIN_C = 30.0                               # alert at once above this
TEMP_STALE_S = 30.0                              # ignore temp older than this (sensor unplugged)
UNATTENDED_TIMEOUT_S = 20 if DEMO_MODE else 300  # alert anyway after this
REALERT_PERIOD_S = 60 if DEMO_MODE else 300

# ---------------- Mode 2: rideshare passenger ----------------
END_TRIP_CHECK_S = 5 if DEMO_MODE else 10

# ---------------- Mode 3: panic + crash ----------------
PANIC_CONFIRM_WINDOW_S = 5.0     # second short press must come within this
CRASH_CANCEL_WINDOW_S = 10 if DEMO_MODE else 15
CRASH_ONLY_WHEN_DRIVING = True   # ignore impacts with ignition off (door slams)

# GPS fixes older than this are reported as "last known".
GPS_STALE_S = 30.0
