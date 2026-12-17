"""Export yolo11n.pt to ONNX for the UNO Q. Run this on a laptop/PC, not the board.

    pip install ultralytics onnx onnxslim
    python uno_q_app/tools/export_onnx.py            # 320 px (default)
    python uno_q_app/tools/export_onnx.py --imgsz 416

Writes uno_q_app/python/models/yolo11n_<imgsz>.onnx. If you change the size,
also change MODEL_PATH and MODEL_IMGSZ in python/config.py.
"""
import argparse
import shutil
from pathlib import Path

from ultralytics import YOLO

ROOT = Path(__file__).resolve().parents[2]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--weights", default=str(ROOT / "Detection_Prototyping" / "yolo11n.pt"))
    ap.add_argument("--imgsz", type=int, default=320)
    args = ap.parse_args()

    out = Path(YOLO(args.weights).export(format="onnx", imgsz=args.imgsz, opset=12, simplify=True))
    dest = ROOT / "uno_q_app" / "python" / "models" / f"yolo11n_{args.imgsz}.onnx"
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(out), dest)
    print(f"wrote {dest}")


if __name__ == "__main__":
    main()
