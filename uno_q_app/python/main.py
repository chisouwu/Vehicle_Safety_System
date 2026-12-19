"""Vehicle Safety System - Linux side (App Lab Python app on the UNO Q).

Threads:
  - Bridge thread: receives MCU events (buttons, ignition, GPS, crash, temp)
  - camera thread: grabs webcam frames and runs YOLO11n person detection
  - blynk thread: sends events / datastreams to Blynk.Cloud
  - App loop (user_loop): runs the state machine timers and sends queued
    commands to the MCU. Bridge.call() is not allowed from inside a Bridge
    callback, so every MCU command goes through `mcu_cmds` and this loop.
"""
import faulthandler
import queue
import threading
import time
import traceback

from arduino.app_utils import App, Bridge

import config as C
from blynk_client import BlynkClient
from detector import CameraWorker, PersonDetector
from safety_logic import SafetyLogic

faulthandler.enable()  # print a traceback to the logs if Python itself crashes
lock = threading.Lock()          # SafetyLogic is touched from several threads
mcu_cmds: "queue.Queue[tuple]" = queue.Queue()
blynk = BlynkClient(C.blynk_token(), C.BLYNK_SERVER)
_last_datastreams = 0.0


def now() -> float:
    return time.monotonic()


class Outputs:
    def alert(self, code, text):
        blynk.log_event(code, text)

    def buzzer(self, pattern):
        mcu_cmds.put(("set_buzzer", pattern))

    def led(self, name, on):
        mcu_cmds.put(("set_led", name, 1 if on else 0))

    def status(self, text):
        print(f"[status] {text}", flush=True)
        blynk.update({C.VPIN_STATUS: text})


logic = SafetyLogic(Outputs(), now())


# ---------------- MCU -> Linux (Bridge callbacks) ----------------
_had_fix = False


def on_gps(fix, lat, lon, speed, sats):
    global _had_fix
    if bool(fix) != _had_fix:
        _had_fix = bool(fix)
        print(f"[mcu] GPS {'fix acquired' if fix else 'fix lost'}: {lat:.5f}, {lon:.5f}, {sats} sats", flush=True)
    with lock:
        logic.on_gps(bool(fix), float(lat), float(lon), float(speed), int(sats), now())


def on_ignition(on):
    with lock:
        logic.on_ignition(bool(on), now())


def on_button(name, kind):
    print(f"[mcu] button {name} {kind}")
    with lock:
        logic.on_button(str(name), str(kind), now())


def on_crash(kind, value):
    print(f"[mcu] crash {kind} {value:.2f}")
    with lock:
        logic.on_crash(str(kind), float(value), now())


def on_temp(celsius):
    if logic.temp_c is None:
        print(f"[mcu] first DHT11 reading: {celsius:.1f} C", flush=True)
    with lock:
        logic.on_temp(float(celsius), now())


def on_imu_ok(ok):
    print(f"[mcu] Modulino Movement {'found' if ok else 'NOT FOUND - crash detection off'}")


Bridge.provide("gps", on_gps)
Bridge.provide("ignition", on_ignition)
Bridge.provide("button", on_button)
Bridge.provide("crash", on_crash)
Bridge.provide("temp", on_temp)
Bridge.provide("imu_ok", on_imu_ok)


_last_diag = 0.0


def on_diag(text):
    # MCU health line every 5 s; print every 30 s to keep the log readable
    global _last_diag
    if now() - _last_diag >= 30:
        _last_diag = now()
        print(f"[diag] {text}", flush=True)


Bridge.provide("diag", on_diag)


# ---------------- camera ----------------
def on_detection(people, max_conf):
    with lock:
        logic.on_detection(people, now())


camera = CameraWorker(
    PersonDetector(C.MODEL_PATH, C.MODEL_IMGSZ, C.CONF_THRESHOLD),
    on_detection, C.CAMERA_INDEX, C.CAMERA_SIZE, C.ROI, C.DETECT_PERIOD_S,
    debug_path=(C.HERE.parent / "debug" / "last.jpg") if C.SAVE_DEBUG_FRAME else None,
)
camera.start()


# ---------------- main loop ----------------
def push_datastreams(t):
    global _last_datastreams
    if t - _last_datastreams < C.DATASTREAM_PERIOD_S:
        return
    _last_datastreams = t
    with lock:
        vals = {C.VPIN_PEOPLE: logic.people,
                C.VPIN_IGNITION: int(bool(logic.ignition_on))}
        temp_c = logic.current_temp(t)
        if temp_c is not None:
            vals[C.VPIN_TEMP] = round(temp_c, 1)
        if logic.gps is not None:
            vals[C.VPIN_LAT] = round(logic.gps.lat, 6)
            vals[C.VPIN_LON] = round(logic.gps.lon, 6)
    blynk.update(vals)


def loop():
    # An exception escaping the loop would stop the whole app, so log it and carry on.
    try:
        step()
    except Exception:
        print("ERROR in loop:\n" + traceback.format_exc(), flush=True)
        time.sleep(1)


def step():
    t = now()
    with lock:
        logic.tick(t)
    while True:
        try:
            cmd = mcu_cmds.get_nowait()
        except queue.Empty:
            break
        try:
            Bridge.call(*cmd)
        except Exception as e:  # MCU busy or rebooting: don't kill the app
            print(f"[mcu] {cmd[0]} failed: {e}")
    push_datastreams(t)
    time.sleep(0.1)


print("Vehicle Safety System starting")
mcu_cmds.put(("set_led", "status", 1))
App.run(user_loop=loop)
