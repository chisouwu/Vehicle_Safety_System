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


def test_auto_tries_nodes_until_one_gives_frames(monkeypatch):
    monkeypatch.setattr(detector.cv2, "VideoCapture", FakeCap)
    monkeypatch.setattr(detector, "_video_name", lambda i: "USB camera")
    monkeypatch.setattr("glob.glob", lambda pat: ["/dev/video0", "/dev/video1", "/dev/video10", "/dev/video2"] if pat == "/dev/video*" else [])
    monkeypatch.delenv("VIDEO_DEVICE", raising=False)
    idx, cap = detector.find_camera("auto", log=lambda m: None)
    assert idx == 2 and cap.idx == 2


def test_app_lab_video_device_env_is_tried_first(monkeypatch):
    opened = []

    class Cap(FakeCap):
        def __init__(self, idx, backend=None):
            opened.append(idx)
            super().__init__(idx)

    monkeypatch.setattr(detector.cv2, "VideoCapture", Cap)
    monkeypatch.setattr(detector, "_video_name", lambda i: "HD Pro Webcam C920")
    monkeypatch.setattr("glob.glob", lambda pat: ["/dev/video2", "/dev/video7"] if pat == "/dev/video*" else [])
    monkeypatch.setenv("VIDEO_DEVICE", "/dev/video2")
    assert detector.find_camera("auto", log=lambda m: None)[0] == 2
    assert opened == [2]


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

    names = {0: "ope_input", 1: "ope_params", 2: "ope_disp_output", 3: "qcom-venus-encoder",
             4: "qcom-venus-decoder", 5: "HD Pro Webcam C920", 6: "HD Pro Webcam C920"}
    monkeypatch.setattr(detector.cv2, "VideoCapture", Cap)
    monkeypatch.setattr(detector, "_video_name", lambda i: names.get(i, "?"))
    monkeypatch.setattr("glob.glob", lambda pat: [f"/dev/video{i}" for i in range(7)] if pat == "/dev/video*" else [])
    monkeypatch.delenv("VIDEO_DEVICE", raising=False)
    FakeCap.working = {5}
    assert detector.find_camera("auto", log=lambda m: None)[0] == 5
    assert opened == [5]  # Qualcomm ope_/venus nodes are never opened (as on Kevin's board)
    FakeCap.working = {2}
