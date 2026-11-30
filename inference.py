import json
from pathlib import Path
from ultralytics import YOLO

# --- Configuration ---
BASE_DIR = Path(__file__).resolve().parent
MODEL_PATH = BASE_DIR / "yolo11n.pt"
MANIFEST_PATH = BASE_DIR / "training" / "info.labels"
IMAGES_DIR = BASE_DIR / "training"    # Folder containing the images listed in 'path'
CONF_THRESHOLD = 0.35          # Lower this (e.g. 0.25) if partial heads/torsos get missed
SAVE_ANNOTATED = True          # Saves bounding-box debug images to ./eval_output/
OUTPUT_DIR = Path("eval_output")

# COCO class ID 0 is 'person'
PERSON_CLASS_ID = 0


def normalize_label(raw_label: str) -> str:
    """Normalizes 'Occupied ', 'Empty', and 'empty' into 'occupied' or 'empty'."""
    cleaned = raw_label.strip().lower()
    if cleaned == "occupied":
        return "occupied"
    if cleaned == "empty":
        return "empty"
    raise ValueError(f"Unexpected label: {raw_label!r}")


def main():
    model = YOLO(MODEL_PATH)

    with open(MANIFEST_PATH, "r", encoding="utf-8") as f:
        manifest = json.load(f)

    files = manifest.get("files", [])
    if not files:
        print("No files found in manifest.")
        return

    if SAVE_ANNOTATED:
        OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    # Confusion matrix counters
    tp = fp = tn = fn = 0
    missing_files = 0
    misclassified = []

    for entry in files:
        rel_path = entry["path"]
        img_path = IMAGES_DIR / rel_path
        ground_truth = normalize_label(entry["label"]["label"])

        if not img_path.exists():
            missing_files += 1
            print(f"[MISSING] {img_path}")
            continue

        # Run inference filtering strictly for COCO class 0 ('person')
        results = model.predict(
            source=str(img_path),
            classes=[PERSON_CLASS_ID],
            conf=CONF_THRESHOLD,
            imgsz=320,
            verbose=False,
        )
        result = results[0]

        person_boxes = result.boxes
        num_people = len(person_boxes)
        max_conf = float(person_boxes.conf.max()) if num_people > 0 else 0.0

        predicted = "occupied" if num_people > 0 else "empty"

        # Update metrics
        if ground_truth == "occupied" and predicted == "occupied":
            tp += 1
        elif ground_truth == "empty" and predicted == "occupied":
            fp += 1
            misclassified.append((entry["name"], ground_truth, predicted, max_conf, num_people))
        elif ground_truth == "empty" and predicted == "empty":
            tn += 1
        elif ground_truth == "occupied" and predicted == "empty":
            fn += 1
            misclassified.append((entry["name"], ground_truth, predicted, max_conf, num_people))

        if SAVE_ANNOTATED:
            # Save into subfolders by outcome (TP, FP, TN, FN) for quick visual review
            tag = (
                "TP" if (ground_truth == "occupied" and predicted == "occupied") else
                "FP" if (ground_truth == "empty" and predicted == "occupied") else
                "TN" if (ground_truth == "empty" and predicted == "empty") else
                "FN"
            )
            sub_dir = OUTPUT_DIR / tag
            sub_dir.mkdir(exist_ok=True)
            result.save(filename=str(sub_dir / f"{entry['name']}.jpg"))

    evaluated = tp + fp + tn + fn
    accuracy = (tp + tn) / evaluated if evaluated else 0.0
    precision = tp / (tp + fp) if (tp + fp) else 0.0
    recall = tp / (tp + fn) if (tp + fn) else 0.0

    print("\n" + "=" * 45)
    print(f"Evaluated {evaluated}/{len(files)} images (conf >= {CONF_THRESHOLD})")
    if missing_files:
        print(f"Missing files skipped: {missing_files}")
    print("=" * 45)
    print(f"Accuracy:  {accuracy:.1%} ({tp + tn}/{evaluated})")
    print(f"Precision: {precision:.1%}")
    print(f"Recall:    {recall:.1%}")
    print("-" * 45)
    print(f"True Positives  (Occupied -> Occupied): {tp}")
    print(f"True Negatives  (Empty    -> Empty):    {tn}")
    print(f"False Positives (Empty    -> Occupied): {fp}")
    print(f"False Negatives (Occupied -> Empty):    {fn}")
    print("=" * 45)

    if misclassified:
        print("\nMisclassified Images:")
        for name, gt, pred, conf, count in misclassified:
            print(f"  - {name}: actual={gt}, pred={pred} (people={count}, max_conf={conf:.2f})")


if __name__ == "__main__":
    main()