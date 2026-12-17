import detector


class FakeCap:
    working = {2}

    def __init__(self, idx, backend=None):
        self.idx = idx
        self.released = False

    def isOpened(self):
        return True  # codec nodes open fine but give no frames

    def set(self, *a):
        pass

    def read(self):
        return (True, object()) if self.idx in self.working else (False, None)

    def release(self):
        self.released = True


def test_auto_skips_codec_nodes(monkeypatch):
    monkeypatch.setattr(detector.cv2, "VideoCapture", FakeCap)
    monkeypatch.setattr("glob.glob", lambda pat: ["/dev/video0", "/dev/video1", "/dev/video10", "/dev/video2"])
    idx, cap = detector.find_camera("auto")
    assert idx == 2 and cap.idx == 2


def test_explicit_index(monkeypatch):
    monkeypatch.setattr(detector.cv2, "VideoCapture", FakeCap)
    assert detector.find_camera("2")[0] == 2
    assert detector.find_camera(0) == (None, None)
