import requests

from blynk_client import BlynkClient


class Resp:
    def __init__(self, code, text=""):
        self.status_code, self.text = code, text


class FakeSession:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def get(self, url, params=None, timeout=None):
        self.calls.append((url, params))
        r = self.responses.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


def test_log_event_url_and_params():
    s = FakeSession([Resp(200)])
    c = BlynkClient("TOK", "ny3.blynk.cloud", session=s, log=lambda m: None)
    c.log_event("panic_silent", "hello")
    c.flush()
    url, params = s.calls[0]
    assert url == "https://ny3.blynk.cloud/external/api/logEvent"
    assert params == {"token": "TOK", "code": "panic_silent", "description": "hello"}


def test_batch_update_params():
    s = FakeSession([Resp(200)])
    c = BlynkClient("TOK", session=s, log=lambda m: None)
    c.update({"V0": "Driving", "V1": 2})
    c.flush()
    url, params = s.calls[0]
    assert url.endswith("/external/api/batch/update")
    assert params == [("token", "TOK"), ("V0", "Driving"), ("V1", "2")]


def test_event_retried_after_network_error(monkeypatch):
    monkeypatch.setattr("blynk_client.time.sleep", lambda s: None)
    s = FakeSession([requests.ConnectionError(), Resp(200)])
    c = BlynkClient("TOK", session=s, log=lambda m: None)
    c.log_event("crash_detected", "x")
    c.flush()
    assert len(s.calls) == 2


def test_no_token_sends_nothing():
    s = FakeSession([])
    c = BlynkClient("", session=s, log=lambda m: None)
    c.log_event("panic_silent", "x")
    c.flush()
    assert s.calls == []
