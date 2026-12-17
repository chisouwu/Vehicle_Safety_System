"""Person detection with YOLO11n exported to ONNX, run by onnxruntime.

PyTorch (and therefore the `ultralytics` package) currently crashes on the
UNO Q CPU, so the model is exported once on a laptop
(tools/export_onnx.py) and only onnxruntime + OpenCV run on the board.
"""
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, List, Optional, Tuple

import cv2
import numpy as np
import onnxruntime as ort

PERSON_CLASS_ID = 0  # COCO


@dataclass
class Detection:
    box: Tuple[int, int, int, int]  # x1, y1, x2, y2 in frame pixels
    conf: float


def nms(boxes_xyxy: np.ndarray, scores: np.ndarray, iou_thresh: float) -> List[int]:
    """Plain NumPy non-maximum suppression. Used instead of cv2.dnn.NMSBoxes
    because the OpenCV build inside App Lab's Python container has no dnn module."""
    x1, y1, x2, y2 = boxes_xyxy.T
    areas = np.maximum(0, x2 - x1) * np.maximum(0, y2 - y1)
    order = scores.argsort()[::-1]
    keep = []
    while order.size:
        i = order[0]
        keep.append(int(i))
        rest = order[1:]
        xx1 = np.maximum(x1[i], x1[rest])
        yy1 = np.maximum(y1[i], y1[rest])
        xx2 = np.minimum(x2[i], x2[rest])
        yy2 = np.minimum(y2[i], y2[rest])
        inter = np.maximum(0, xx2 - xx1) * np.maximum(0, yy2 - yy1)
        iou = inter / (areas[i] + areas[rest] - inter + 1e-9)
        order = rest[iou <= iou_thresh]
    return keep


class PersonDetector:
    def __init__(self, model_path: Path, imgsz: int = 320, conf: float = 0.35,
                 iou: float = 0.45, threads: int = 3):
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = threads  # leave a core for the rest
        self.session = ort.InferenceSession(
            str(model_path), sess_options=opts,
            providers=["CPUExecutionProvider"])
        self.input_name = self.session.get_inputs()[0].name
        self.imgsz = imgsz
        self.conf = conf
        self.iou = iou

    def _letterbox(self, img: np.ndarray):
        h, w = img.shape[:2]
        r = min(self.imgsz / h, self.imgsz / w)
        nh, nw = int(round(h * r)), int(round(w * r))
        resized = cv2.resize(img, (nw, nh), interpolation=cv2.INTER_LINEAR)
        top = (self.imgsz - nh) // 2
        left = (self.imgsz - nw) // 2
        canvas = np.full((self.imgsz, self.imgsz, 3), 114, dtype=np.uint8)
        canvas[top:top + nh, left:left + nw] = resized
        return canvas, r, left, top

    def detect(self, bgr: np.ndarray) -> List[Detection]:
        img, r, padx, pady = self._letterbox(bgr)
        blob = img[:, :, ::-1].transpose(2, 0, 1)[None].astype(np.float32) / 255.0
        out = self.session.run(None, {self.input_name: blob})[0]  # (1, 84, N)
        preds = out[0].T                      # (N, 84): cx, cy, w, h, 80 scores
        scores = preds[:, 4 + PERSON_CLASS_ID]
        keep = scores >= self.conf
        if not np.any(keep):
            return []
        boxes, scores = preds[keep, :4], scores[keep]
        # cx,cy,w,h (letterboxed) -> x,y,w,h (original frame)
        x = (boxes[:, 0] - boxes[:, 2] / 2 - padx) / r
        y = (boxes[:, 1] - boxes[:, 3] / 2 - pady) / r
        w = boxes[:, 2] / r
        h = boxes[:, 3] / r
        xyxy = np.stack([x, y, x + w, y + h], axis=1)
        H, W = bgr.shape[:2]
        dets = []
        for i in nms(xyxy, scores, self.iou):
            x1, y1 = max(0, int(x[i])), max(0, int(y[i]))
            x2, y2 = min(W - 1, int(x[i] + w[i])), min(H - 1, int(y[i] + h[i]))
            dets.append(Detection((x1, y1, x2, y2), float(scores[i])))
        return dets


def _video_name(idx: int) -> str:
    try:
        with open(f"/sys/class/video4linux/video{idx}/name") as f:
            return f.read().strip()
    except OSError:
        return "?"


# Qualcomm hardware blocks that show up as /dev/videoN but are not cameras:
# "ope_*" (image processing engine) and "qcom-venus-*" (video codec).
NOT_A_CAMERA = ("ope_", "venus", "qcom", "codec")


def _camera_candidates():
    """Real cameras first, the same way Arduino App Lab picks them.

    1. $VIDEO_DEVICE, which App Lab sets in the app's container
    2. /dev/v4l/by-id/*index0 (only real USB cameras get a by-id link)
    3. every other /dev/videoN whose name isn't a Qualcomm hardware block
    """
    import glob
    import os
    import re
    out = []

    def add(path):
        m = re.search(r"video(\d+)$", os.path.realpath(path))
        if m and int(m.group(1)) not in out:
            out.append(int(m.group(1)))

    if os.environ.get("VIDEO_DEVICE"):
        add(os.environ["VIDEO_DEVICE"])
    for link in sorted(glob.glob("/dev/v4l/by-id/*index0")):
        add(link)
    nums = (re.search(r"(\d+)$", p) for p in glob.glob("/dev/video*"))
    for idx in sorted(int(m.group(1)) for m in nums if m):
        name = _video_name(idx).lower()
        if not any(k in name for k in NOT_A_CAMERA):
            add(f"/dev/video{idx}")
    return out


def find_camera(preferred="auto", size=(640, 480), log=print):
    """Open a USB webcam and return (index, cv2.VideoCapture), or (None, None).

    On the UNO Q, /dev/video0-4 are Qualcomm hardware blocks (image processor
    and video codec), so the webcam is usually /dev/video5 or higher. With
    preferred="auto", only real cameras are tried (see _camera_candidates) and
    the first that returns a frame is used. Pass a number to force one.
    """
    if preferred not in (None, "auto"):
        candidates = [int(preferred)]
    else:
        candidates = _camera_candidates()
        if not candidates:
            log("[camera] no camera visible to this program (/dev/v4l/by-id is empty)")
    for idx in candidates:
        name = _video_name(idx)
        cap = cv2.VideoCapture(idx, cv2.CAP_V4L2)
        if not cap.isOpened():
            log(f"[camera] /dev/video{idx} ({name}): could not open")
            cap.release()
            continue
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, size[0])
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, size[1])
        ok, frame = read_frame(cap)
        if ok:
            log(f"[camera] using /dev/video{idx} ({name}), frame {frame.shape[1]}x{frame.shape[0]}")
            return idx, cap
        log(f"[camera] /dev/video{idx} ({name}): opened but gave no frame")
        cap.release()
    return None, None


def read_frame(cap, tries: int = 5):
    """cap.read() with a few retries: the first frames after opening, or a
    single slow USB transfer, can fail without the camera being gone."""
    for _ in range(tries):
        ok, frame = cap.read()
        if ok and frame is not None:
            return True, frame
        time.sleep(0.1)
    return False, None


def crop_roi(frame: np.ndarray, roi) -> Tuple[np.ndarray, int, int]:
    h, w = frame.shape[:2]
    x1, y1 = int(w * roi[0]), int(h * roi[1])
    x2, y2 = int(w * roi[2]), int(h * roi[3])
    return frame[y1:y2, x1:x2], x1, y1


def annotate(frame, dets: List[Detection], ox: int, oy: int, roi_box) -> np.ndarray:
    out = frame.copy()
    cv2.rectangle(out, roi_box[:2], roi_box[2:], (255, 180, 0), 2)
    for d in dets:
        x1, y1, x2, y2 = d.box
        cv2.rectangle(out, (x1 + ox, y1 + oy), (x2 + ox, y2 + oy), (0, 0, 220), 2)
        cv2.putText(out, f"person {d.conf:.2f}", (x1 + ox, max(15, y1 + oy - 5)),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 0, 220), 1)
    return out


class CameraWorker(threading.Thread):
    """Grabs frames continuously (so the buffer never goes stale) and runs the
    detector every `period_s`. Reports (people_count, max_conf) to `on_result`.
    Reports camera failures through `on_error` and keeps retrying."""

    def __init__(self, detector: PersonDetector, on_result: Callable[[int, float], None],
                 camera_index=0, size=(640, 480), roi=(0, 0, 1, 1), period_s=0.5,
                 debug_path: Optional[Path] = None,
                 on_error: Optional[Callable[[str], None]] = None):
        super().__init__(daemon=True, name="camera")
        self.detector = detector
        self.on_result = on_result
        self.on_error = on_error or (lambda msg: print(msg, flush=True))
        self.camera_index = camera_index
        self.size = size
        self.roi = roi
        self.period_s = period_s
        self.debug_path = debug_path
        self._stop = threading.Event()

    def stop(self):
        self._stop.set()

    def run(self):
        while not self._stop.is_set():
            idx, cap = find_camera(self.camera_index, self.size, log=self.on_error)
            if cap is None:
                self.on_error(f"no working camera (tried {self.camera_index}), retrying")
                time.sleep(3)
                continue
            last = 0.0
            while not self._stop.is_set():
                ok, frame = read_frame(cap)
                if not ok:
                    self.on_error("camera stopped giving frames, reopening")
                    break
                now = time.monotonic()
                if now - last < self.period_s:
                    continue
                last = now
                crop, ox, oy = crop_roi(frame, self.roi)
                try:
                    dets = self.detector.detect(crop)
                except Exception as e:  # keep the thread alive; report the cause
                    self.on_error(f"detector error: {e!r}")
                    continue
                self.on_result(len(dets), max((d.conf for d in dets), default=0.0))
                if self.debug_path is not None:
                    h, w = frame.shape[:2]
                    roi_box = (ox, oy, int(w * self.roi[2]), int(h * self.roi[3]))
                    self.debug_path.parent.mkdir(parents=True, exist_ok=True)
                    cv2.imwrite(str(self.debug_path), annotate(frame, dets, ox, oy, roi_box))
            cap.release()
            time.sleep(1)
