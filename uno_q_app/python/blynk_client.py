"""Minimal Blynk.Cloud client over the device HTTPS API.

Endpoints used (docs.blynk.io, "Device HTTPS API"):
  GET https://{server}/external/api/logEvent?token=..&code=..&description=..
  GET https://{server}/external/api/batch/update?token=..&V0=..&V1=..

Requests are sent from a background thread so a slow or missing network
never blocks the safety logic. Events are retried; datastream updates are
dropped if they fail (the next update replaces them anyway).
"""
import queue
import threading
import time
from typing import Dict, Optional

import requests

MAX_DESCRIPTION = 255  # keep event text short; Blynk truncates long text


class BlynkClient:
    def __init__(self, token: str, server: str = "blynk.cloud", timeout_s: float = 8.0,
                 retries: int = 5, log=print, session: Optional[requests.Session] = None):
        self.token = token
        self.base = f"https://{server}/external/api"
        self.timeout_s = timeout_s
        self.retries = retries
        self.log = log
        self.http = session or requests.Session()
        self._q: "queue.Queue[tuple]" = queue.Queue()
        self._thread = threading.Thread(target=self._run, daemon=True, name="blynk")
        self.enabled = bool(token)
        if not self.enabled:
            self.log("[blynk] no auth token set: alerts will only be printed")
        else:
            self.log(f"[blynk] server {server}, token {token[:4]}... ({len(token)} chars)")
        self._thread.start()

    # ---- public, non-blocking ----
    def log_event(self, code: str, description: str):
        self.log(f"[blynk] EVENT {code}: {description}")
        if self.enabled:
            self._q.put(("event", code, description[:MAX_DESCRIPTION], 0))

    def update(self, values: Dict[str, object]):
        if self.enabled and values:
            self._q.put(("update", values, None, 0))

    # ---- worker ----
    def _send(self, kind, a, b) -> bool:
        if kind == "event":
            url = f"{self.base}/logEvent"
            params = {"token": self.token, "code": a, "description": b}
        else:
            url = f"{self.base}/batch/update"
            params = [("token", self.token)] + [(k, str(v)) for k, v in a.items()]
        try:
            r = self.http.get(url, params=params, timeout=self.timeout_s)
        except requests.RequestException as e:
            self.log(f"[blynk] {kind} failed: {e.__class__.__name__}")
            return False
        if r.status_code == 200:
            return True
        # 400 = bad token / unknown event code: retrying won't help.
        self.log(f"[blynk] {kind} HTTP {r.status_code}: {r.text[:120]}")
        if "Invalid token" in r.text:
            self.log("[blynk] check the token is the current one from Device Info, and that "
                     "python/blynk_server.txt names your region's server (e.g. ny3.blynk.cloud)")
        return r.status_code == 400

    def _run(self):
        while True:
            kind, a, b, attempt = self._q.get()
            try:
                if not self._send(kind, a, b) and kind == "event" \
                        and attempt + 1 < self.retries:
                    time.sleep(min(30, 2 ** attempt))
                    self._q.put((kind, a, b, attempt + 1))
            finally:
                self._q.task_done()

    def flush(self, timeout_s: float = 10.0):
        """Wait until the queue is empty (used by tests and on shutdown)."""
        end = time.monotonic() + timeout_s
        while self._q.unfinished_tasks and time.monotonic() < end:
            time.sleep(0.05)
