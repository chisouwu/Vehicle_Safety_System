import numpy as np

from detector import nms


def test_overlapping_boxes_keep_highest():
    boxes = np.array([[0, 0, 10, 10], [1, 1, 11, 11], [50, 50, 60, 60]], float)
    scores = np.array([0.6, 0.9, 0.5])
    assert nms(boxes, scores, 0.45) == [1, 2]


def test_low_overlap_kept():
    boxes = np.array([[0, 0, 10, 10], [8, 8, 18, 18]], float)
    assert sorted(nms(boxes, np.array([0.5, 0.6]), 0.45)) == [0, 1]
