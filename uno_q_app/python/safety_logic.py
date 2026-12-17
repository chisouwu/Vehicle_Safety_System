"""The three safety modes as one state machine.

This module has no hardware or network imports, so it can be unit-tested on
a laptop (see tests/). main.py feeds it events from the MCU and the camera
and gives it an `Outputs` object that talks to the buzzer, LEDs and Blynk.

Modes
  1  Unattended person: ignition OFF, a person stays in view, and either the
     cabin is hot or nobody has come back within UNATTENDED_TIMEOUT_S.
  2  Rideshare passenger: driver presses End Trip, camera still sees a
     person in the rear-seat ROI after END_TRIP_CHECK_S.
  3  Driver distress:
       - panic short press, then a second short press within
         PANIC_CONFIRM_WINDOW_S -> silent alert (two-step verification)
       - panic held 2 s -> loud alarm + urgent alert (MCU starts the alarm)
       - crash (impact or rollover) -> countdown buzzer; any button cancels;
         otherwise an urgent crash alert is sent
       - End Trip held 2 s silences an active alarm
"""
from collections import deque
from dataclasses import dataclass
from typing import Optional, Protocol

import config as C


class Outputs(Protocol):
    def alert(self, code: str, text: str) -> None: ...
    def buzzer(self, pattern: str) -> None: ...      # off|chirp|countdown|alarm
    def led(self, name: str, on: bool) -> None: ...
    def status(self, text: str) -> None: ...


@dataclass
class GpsFix:
    lat: float
    lon: float
    speed_kmh: float
    sats: int
    at: float  # monotonic time


class SafetyLogic:
    def __init__(self, out: Outputs, now: float):
        self.out = out
        self.ignition_on: Optional[bool] = None
        self.ignition_changed_at = now
        self.gps: Optional[GpsFix] = None
        self.temp_c: Optional[float] = None
        self.temp_at = 0.0

        self._seen = deque()               # (t, person_seen) samples
        self.people = 0
        self.present_since: Optional[float] = None

        self.m1_last_alert: Optional[float] = None
        self.trip_check_until: Optional[float] = None
        self.panic_armed_until: Optional[float] = None
        self.crash_deadline: Optional[float] = None
        self.crash_kind = ""
        self.alarm_on = False
        self._status = ""

    # ------------------------------------------------------------ helpers
    def location_text(self, now: float) -> str:
        if self.gps is None:
            return "No GPS fix yet."
        age = now - self.gps.at
        link = f"https://maps.google.com/?q={self.gps.lat:.6f},{self.gps.lon:.6f}"
        if age > C.GPS_STALE_S:
            return f"Last known location ({int(age)} s ago): {link}"
        return f"Location: {link}"

    def _alert(self, code: str, text: str, now: float):
        self.out.alert(code, f"{text} {self.location_text(now)}")

    def _set_status(self, text: str):
        if text != self._status:
            self._status = text
            self.out.status(text)

    def person_present(self, now: float) -> bool:
        while self._seen and now - self._seen[0][0] > C.PRESENCE_WINDOW_S:
            self._seen.popleft()
        if not self._seen:
            return False
        hits = sum(1 for _, s in self._seen if s)
        return hits / len(self._seen) >= C.PRESENCE_RATIO

    def _start_alarm(self):
        self.alarm_on = True
        self.out.buzzer("alarm")
        self.out.led("alert", True)

    def _stop_alarm(self):
        self.alarm_on = False
        self.out.buzzer("off")
        self.out.led("alert", False)

    # ------------------------------------------------------------ inputs
    def on_ignition(self, on: bool, now: float):
        if on == self.ignition_on:
            return
        self.ignition_on = on
        self.ignition_changed_at = now
        self.m1_last_alert = None
        mode3_active = self.crash_deadline is not None or self._status.startswith(("Mode 3", "Crash"))
        if on and self.alarm_on and self._status.startswith("Mode 1"):
            self._stop_alarm()  # driver is back; panic/crash alarms need End Trip hold
        if not mode3_active:
            self._set_status("Driving" if on else "Parked")

    def on_gps(self, fix: bool, lat: float, lon: float, speed: float, sats: int, now: float):
        if fix:
            self.gps = GpsFix(lat, lon, speed, sats, now)

    def on_temp(self, celsius: float, now: float):
        self.temp_c = celsius
        self.temp_at = now

    def current_temp(self, now: float) -> Optional[float]:
        """Latest reading, or None if the sensor is missing or has gone quiet."""
        if self.temp_c is None or now - self.temp_at > C.TEMP_STALE_S:
            return None
        return self.temp_c

    def on_detection(self, people: int, now: float):
        self.people = people
        self._seen.append((now, people > 0))
        present = self.person_present(now)
        if present and self.present_since is None:
            self.present_since = now
        elif not present:
            self.present_since = None

    def on_button(self, name: str, kind: str, now: float):
        # Any button cancels a pending crash alert ("I'm OK").
        if self.crash_deadline is not None:
            self.crash_deadline = None
            self._stop_alarm()
            self.out.buzzer("chirp")
            self._set_status("Crash alert cancelled by driver")
            return

        if name == "panic" and kind == "hold":
            # MCU already started the buzzer; mirror that state here.
            self.panic_armed_until = None
            self._start_alarm()
            self._alert(C.EVENT_PANIC_URGENT, "URGENT: driver pressed and held the panic button.", now)
            self._set_status("Mode 3: urgent panic alarm")
        elif name == "panic" and kind == "press":
            if self.panic_armed_until is not None and now <= self.panic_armed_until:
                self.panic_armed_until = None
                self._alert(C.EVENT_PANIC_SILENT, "Silent panic alert from the driver.", now)
                self._set_status("Mode 3: silent panic sent")
            else:
                self.panic_armed_until = now + C.PANIC_CONFIRM_WINDOW_S  # step 1 of 2
        elif name == "end_trip" and kind == "hold":
            if self.alarm_on:
                self._stop_alarm()
                self._set_status("Alarm silenced by driver")
        elif name == "end_trip" and kind == "press":
            self.trip_check_until = now + C.END_TRIP_CHECK_S
            self._set_status("Mode 2: checking rear seat")

    def on_crash(self, kind: str, value: float, now: float):
        if C.CRASH_ONLY_WHEN_DRIVING and not self.ignition_on:
            return
        if self.crash_deadline is not None:
            return
        self.crash_kind = f"{kind} ({value:.1f} {'g' if kind == 'impact' else 'deg'})"
        self.crash_deadline = now + C.CRASH_CANCEL_WINDOW_S
        if not self.alarm_on:  # never downgrade an alarm that is already sounding
            self.out.buzzer("countdown")
        self.out.led("alert", True)
        self._set_status(f"Mode 3: possible crash, {int(C.CRASH_CANCEL_WINDOW_S)} s to cancel")

    # ------------------------------------------------------------ timers
    def tick(self, now: float):
        if self.panic_armed_until is not None and now > self.panic_armed_until:
            self.panic_armed_until = None

        # Crash countdown expired -> send.
        if self.crash_deadline is not None and now >= self.crash_deadline:
            self.crash_deadline = None
            self._start_alarm()
            self._alert(C.EVENT_CRASH,
                        f"URGENT: possible crash detected, {self.crash_kind}, driver did not respond.", now)
            self._set_status("Mode 3: crash alert sent")

        # Mode 2: end-trip check window finished.
        if self.trip_check_until is not None and now >= self.trip_check_until:
            self.trip_check_until = None
            if self.person_present(now):
                self.out.buzzer("chirp")
                self._alert(C.EVENT_PASSENGER,
                            f"Trip ended but {max(self.people, 1)} person(s) still detected in the rear seat.", now)
                self._set_status("Mode 2: passenger still in car")
            else:
                self.out.buzzer("chirp")
                self._set_status("Mode 2: rear seat clear")

        self._tick_mode1(now)

    def _tick_mode1(self, now: float):
        parked = self.ignition_on is False and \
            now - self.ignition_changed_at >= C.PARK_ARM_DELAY_S
        if not parked:
            return
        if self.present_since is None:
            if self._status.startswith("Mode 1") and self.alarm_on:
                self._stop_alarm()  # person left / was picked up
            if not self._status.startswith(("Mode 3", "Crash")):
                self._set_status("Parked: cabin clear")
            return

        alone_for = now - self.present_since
        temp_c = self.current_temp(now)
        hot = temp_c is not None and temp_c >= C.HOT_CABIN_C
        if not (hot or alone_for >= C.UNATTENDED_TIMEOUT_S):
            self._set_status("Mode 1: person detected in parked car, monitoring")
            return
        if self.m1_last_alert is not None and now - self.m1_last_alert < C.REALERT_PERIOD_S:
            return
        self.m1_last_alert = now
        if not self.alarm_on:
            self._start_alarm()
        reason = (f"cabin is {temp_c:.0f} C" if hot
                  else f"alone for {int(alone_for)} s")
        temp = f" Cabin {temp_c:.0f} C." if temp_c is not None else ""
        self._alert(C.EVENT_UNATTENDED,
                    f"Person left in parked vehicle ({reason}).{temp}", now)
        self._set_status("Mode 1: UNATTENDED PERSON ALERT")
