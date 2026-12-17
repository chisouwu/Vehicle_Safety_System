"""Unit tests for the three modes. Run from the repo root:  pytest uno_q_app/tests"""
import config as C
from safety_logic import SafetyLogic


class FakeOut:
    def __init__(self):
        self.alerts, self.buzz, self.leds, self.statuses = [], [], [], []

    def alert(self, code, text):
        self.alerts.append((code, text))

    def buzzer(self, p):
        self.buzz.append(p)

    def led(self, name, on):
        self.leds.append((name, on))

    def status(self, t):
        self.statuses.append(t)

    def codes(self):
        return [c for c, _ in self.alerts]


def make(t=0.0, ignition=True):
    out = FakeOut()
    lg = SafetyLogic(out, t)
    lg.on_ignition(ignition, t)
    return lg, out


def feed_people(lg, people, t0, t1, step=0.5):
    t = t0
    while t <= t1:
        lg.on_detection(people, t)
        lg.tick(t)
        t += step
    return t


# ---------------- Mode 1 ----------------
def test_mode1_timer_alert_when_no_temp_sensor():
    lg, out = make(ignition=False)
    end = C.PARK_ARM_DELAY_S + C.UNATTENDED_TIMEOUT_S + 5
    feed_people(lg, 1, 0, end)
    assert out.codes() == [C.EVENT_UNATTENDED]
    assert "alarm" in out.buzz


def test_mode1_hot_cabin_alerts_immediately_after_arm_delay():
    lg, out = make(ignition=False)
    t = 0.0
    while t <= C.PARK_ARM_DELAY_S + 2:
        lg.on_temp(35.0, t)  # sensor reports every few seconds
        lg.on_detection(1, t)
        lg.tick(t)
        t += 0.5
    assert out.codes() == [C.EVENT_UNATTENDED]
    assert "35 C" in out.alerts[0][1]


def test_mode1_no_alert_when_cabin_empty_or_driving():
    lg, out = make(ignition=False)
    feed_people(lg, 0, 0, 200)
    lg2, out2 = make(ignition=True)
    feed_people(lg2, 1, 0, 200)
    assert out.alerts == [] and out2.alerts == []


def test_mode1_realert_period_and_clear_on_ignition():
    lg, out = make(ignition=False)
    t = feed_people(lg, 1, 0, C.PARK_ARM_DELAY_S + C.UNATTENDED_TIMEOUT_S + C.REALERT_PERIOD_S + 2)
    assert out.codes().count(C.EVENT_UNATTENDED) == 2
    lg.on_ignition(True, t)
    assert out.buzz[-1] == "off"


def test_mode1_single_false_positive_frame_is_ignored():
    lg, out = make(ignition=False)
    t = feed_people(lg, 0, 0, 100)
    lg.on_detection(1, t)      # one spurious frame among many empty ones
    feed_people(lg, 0, t + 0.5, 200)
    assert out.alerts == []


# ---------------- Mode 2 ----------------
def test_mode2_passenger_left_after_end_trip():
    lg, out = make()
    feed_people(lg, 1, 0, 5)
    lg.on_button("end_trip", "press", 5)
    feed_people(lg, 1, 5.5, 5 + C.END_TRIP_CHECK_S + 1)
    assert out.codes() == [C.EVENT_PASSENGER]


def test_mode2_clear_rear_seat():
    lg, out = make()
    lg.on_button("end_trip", "press", 0)
    feed_people(lg, 0, 0, C.END_TRIP_CHECK_S + 1)
    assert out.alerts == []
    assert "Mode 2: rear seat clear" in out.statuses


# ---------------- Mode 3: panic ----------------
def test_panic_single_press_does_nothing():
    lg, out = make()
    lg.on_button("panic", "press", 0)
    lg.tick(C.PANIC_CONFIRM_WINDOW_S + 1)
    lg.on_button("panic", "press", C.PANIC_CONFIRM_WINDOW_S + 2)  # starts a new step 1
    assert out.alerts == []


def test_panic_two_presses_sends_silent_alert_without_buzzer():
    lg, out = make()
    lg.on_button("panic", "press", 0)
    lg.on_button("panic", "press", 2)
    assert out.codes() == [C.EVENT_PANIC_SILENT]
    assert "alarm" not in out.buzz


def test_panic_hold_sends_urgent_and_end_trip_hold_silences():
    lg, out = make()
    lg.on_button("panic", "hold", 0)
    assert out.codes() == [C.EVENT_PANIC_URGENT]
    assert lg.alarm_on
    lg.on_button("end_trip", "hold", 10)
    assert not lg.alarm_on and out.buzz[-1] == "off"


def test_alert_includes_gps_link():
    lg, out = make()
    lg.on_gps(True, 42.4733, -83.2219, 0, 7, 0)
    lg.on_button("panic", "hold", 1)
    assert "maps.google.com/?q=42.473300,-83.221900" in out.alerts[0][1]


def test_alert_without_fix_says_so():
    lg, out = make()
    lg.on_button("panic", "hold", 1)
    assert "No GPS fix" in out.alerts[0][1]


# ---------------- Mode 3: crash ----------------
def test_crash_sends_after_countdown():
    lg, out = make()
    lg.on_crash("impact", 3.2, 0)
    assert out.buzz[-1] == "countdown"
    lg.tick(C.CRASH_CANCEL_WINDOW_S - 0.1)
    assert out.alerts == []
    lg.tick(C.CRASH_CANCEL_WINDOW_S)
    assert out.codes() == [C.EVENT_CRASH]
    assert "3.2 g" in out.alerts[0][1]


def test_crash_cancelled_by_any_button():
    lg, out = make()
    lg.on_crash("rollover", 75, 0)
    lg.on_button("panic", "press", 3)
    lg.tick(C.CRASH_CANCEL_WINDOW_S + 5)
    assert out.alerts == []
    assert lg.panic_armed_until is None  # the cancel press must not arm panic


def test_crash_ignored_when_parked():
    lg, out = make(ignition=False)
    lg.on_crash("impact", 3.9, 0)
    lg.tick(100)
    assert C.EVENT_CRASH not in out.codes()


def test_stale_temperature_is_ignored():
    lg, out = make(ignition=True)
    lg.on_temp(40.0, 0)  # one hot reading, then the sensor goes quiet
    t_off = C.TEMP_STALE_S + 5
    lg.on_ignition(False, t_off)
    feed_people(lg, 1, t_off, t_off + C.PARK_ARM_DELAY_S + 2)
    assert out.alerts == []  # would have alerted at once if 40 C were trusted
