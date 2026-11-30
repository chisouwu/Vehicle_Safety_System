import cv2
from ultralytics import YOLO

# --- Configuration ---
MODEL_PATH = "yolo11n.pt"
CAMERA_INDEX = 0          # 0 = built-in/default webcam, 1 = external USB webcam
CONF_THRESHOLD = 0.25
IMGSZ = 640               # Use 416 or 320 when moving to the Arduino UNO Q
PERSON_CLASS_ID = 0       # COCO class 0 = 'person'

# Optional ROI crop (normalized 0.0 to 1.0: x1, y1, x2, y2)
# Set to (0.0, 0.0, 1.0, 1.0) to scan the full frame
ROI = (0.0, 0.0, 1.0, 1.0)


def main():
    model = YOLO(MODEL_PATH)
    cap = cv2.VideoCapture(CAMERA_INDEX)

    if not cap.isOpened():
        print(f"Error: Could not open webcam at index {CAMERA_INDEX}.")
        return

    print("Webcam active. Press 'q' in the video window to quit.")

    while True:
        ret, frame = cap.read()
        if not ret:
            print("Failed to grab frame.")
            break

        h, w, _ = frame.shape
        x1 = int(w * ROI[0])
        y1 = int(h * ROI[1])
        x2 = int(w * ROI[2])
        y2 = int(h * ROI[3])

        # Crop to the rear-seat zone before running inference
        crop = frame[y1:y2, x1:x2]

        results = model.predict(
            source=crop,
            classes=[PERSON_CLASS_ID],
            conf=CONF_THRESHOLD,
            imgsz=IMGSZ,
            verbose=False,
        )
        result = results[0]

        num_people = len(result.boxes)
        occupied = num_people > 0

        # Draw annotated detections back onto the full frame
        annotated_crop = result.plot()
        frame[y1:y2, x1:x2] = annotated_crop

        # Draw the ROI boundary box (blue)
        cv2.rectangle(frame, (x1, y1), (x2, y2), (255, 180, 0), 2)

        # Draw occupancy banner at top-left
        status_text = f"OCCUPIED ({num_people})" if occupied else "EMPTY"
        banner_color = (0, 0, 220) if occupied else (0, 180, 0)
        cv2.rectangle(frame, (10, 10), (280, 55), banner_color, -1)
        cv2.putText(
            frame,
            status_text,
            (20, 42),
            cv2.FONT_HERSHEY_SIMPLEX,
            1.0,
            (255, 255, 255),
            2,
        )

        cv2.imshow("Rear Occupancy Detection (YOLO11n)", frame)

        if cv2.waitKey(1) & 0xFF == ord("q"):
            break

    cap.release()
    cv2.destroyAllWindows()


if __name__ == "__main__":
    main()