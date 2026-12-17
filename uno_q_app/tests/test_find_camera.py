import numpy as np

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
        return (True, np.zeros((480, 640, 3), np.uint8)) if self.idx in self.working else (False, None)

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


def test_auto_skips_codec_by_name(monkeypatch):
    opened = []

    class Cap(FakeCap):
        def __init__(self, idx, backend=None):
            opened.append(idx)
            super().__init__(idx)

    names = {0: "qcom-venus-decoder", 1: "qcom-venus-encoder", 2: "HD Pro Webcam C920"}
    monkeypatch.setattr(detector.cv2, "VideoCapture", Cap)
    monkeypatch.setattr(detector, "_video_name", lambda i: names.get(i, "?"))
    monkeypatch.setattr("glob.glob", lambda pat: ["/dev/video0", "/dev/video1", "/dev/video2"])
    assert detector.find_camera("auto", log=lambda m: None)[0] == 2
    assert opened == [2]  # codec nodes are never opened
