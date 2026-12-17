"""Accuracy check of the ONNX detector on the labeled images in
Detection_Prototyping/training (same metric as Detection_Prototyping/inference.py).
Runs anywhere onnxruntime runs, including on the UNO Q itself:

    python uno_q_app/tools/evaluate_onnx.py
"""
import json
import sys
import time
from pathlib import Path

import cv2

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "uno_q_app" / "python"))
import config as C  # noqa: E402
from detector import PersonDetector  # noqa: E402

DATA = ROOT / "Detection_Prototyping" / "training"


def main():
    det = PersonDetector(C.MODEL_PATH, C.MODEL_IMGSZ, C.CONF_THRESHOLD)
    files = json.loads((DATA / "info.labels").read_text())["files"]
    tp = fp = tn = fn = 0
    times = []
    for e in files:
        img = cv2.imread(str(DATA / e["path"]))
        if img is None:
            continue
        truth = e["label"]["label"].strip().lower() == "occupied"
        t0 = time.perf_counter()
        pred = len(det.detect(img)) > 0
        times.append(time.perf_counter() - t0)
        tp += truth and pred
        fn += truth and not pred
        fp += (not truth) and pred
        tn += (not truth) and not pred
    n = tp + fp + tn + fn
    print(f"images {n}  accuracy {(tp + tn) / n:.1%}  precision {tp / max(1, tp + fp):.1%}  "
          f"recall {tp / max(1, tp + fn):.1%}")
    print(f"TP {tp}  TN {tn}  FP {fp}  FN {fn}")
    times.sort()
    print(f"inference median {1000 * times[len(times) // 2]:.0f} ms/img")


if __name__ == "__main__":
    main()
