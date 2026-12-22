"""CPU vision for a BGR camera frame. No model downloads or frame persistence."""
from __future__ import annotations

from functools import lru_cache
import json
from pathlib import Path
import threading
import time

import numpy as np

from . import CLASSES, MODELS, SIZE, STRIDE, classical
from .classical import cv2


def letterbox(image):
    h, w = image.shape[:2]
    ratio = SIZE / max(h, w)
    rw, rh = max(1, round(w*ratio)), max(1, round(h*ratio))
    left, top = (SIZE-rw)//2, (SIZE-rh)//2
    square = np.zeros((SIZE, SIZE, 3), dtype=np.uint8)
    square[top:top+rh, left:left+rw] = cv2.resize(image, (rw, rh), interpolation=cv2.INTER_AREA)
    return square, (left, top, rw, rh)


def decode(output, bounds=(0, 0, SIZE, SIZE), threshold=.34):
    """Decode objectness, grid offsets, log extents and per-class logits."""
    values = output[0].transpose(1, 2, 0)
    probs = 1 / (1 + np.exp(-np.clip(values[:, :, 0], -30, 30)))
    rows, cols = np.where(probs >= threshold)
    if not len(rows):
        return []
    candidates = values[rows, cols]
    scores = candidates[:, 5:]
    scores = np.exp(scores - scores.max(axis=1, keepdims=True))
    scores /= scores.sum(axis=1, keepdims=True)
    classes = scores.argmax(axis=1)
    conf = scores.max(axis=1) * probs[rows, cols]
    centers = (np.stack([cols, rows], axis=1) + .5 + candidates[:, 1:3]) * STRIDE
    sizes = np.exp(np.clip(candidates[:, 3:5], -2, 3)) * STRIDE
    offset = np.array(bounds[:2])
    scale = np.array(bounds[2:])
    lo = np.clip((centers - .5*sizes - offset) / scale, 0, 1)
    hi = np.clip((centers + .5*sizes - offset) / scale, 0, 1)
    boxes = np.concatenate([lo, hi-lo], axis=1)
    detections = []
    for index, label in enumerate(CLASSES):
        selected = np.where((classes == index) & (conf >= threshold) & ((hi-lo).min(axis=1) > .005))[0]
        if not len(selected):
            continue
        group = boxes[selected]
        keep = cv2.dnn.NMSBoxes((group*10000).astype(int).tolist(), conf[selected].tolist(), threshold, .4)
        for row in np.asarray(keep).reshape(-1):
            i = selected[row]
            detections.append(dict(label=label, confidence=round(float(conf[i]), 4),
                                   **dict(zip(("x", "y", "w", "h"), boxes[i].tolist()))))
    return sorted(detections, key=lambda item: -item["confidence"])[:40]


class Detector:
    def __init__(self, path: Path = MODELS / "asteroid_yolo.onnx"):
        self.lock = threading.Lock()
        self.net = None
        if cv2 is not None and path.is_file():
            try:
                self.net = cv2.dnn.readNetFromONNX(str(path))
                self.net.setPreferableBackend(cv2.dnn.DNN_BACKEND_OPENCV)
                self.net.setPreferableTarget(cv2.dnn.DNN_TARGET_CPU)
            except cv2.error:
                self.net = None

    @property
    def backend(self):
        if cv2 is None:
            return "unavailable"
        return "onnx" if self.net is not None else "classical"

    def metadata(self):
        path = MODELS / "model_card.json"
        # Reports should still be saved if the optional model card is damaged.
        try:
            card = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            card = None
        return {"backend": self.backend, "classes": list(CLASSES),
                "model": card if isinstance(card, dict) else None}

    def detect(self, image):
        start = time.perf_counter()
        if cv2 is None:
            raise RuntimeError("Vision unavailable")
        square, bounds = letterbox(image)
        with self.lock:  # DNN setInput/forward share mutable buffers
            if self.net is not None:
                try:
                    self.net.setInput(cv2.dnn.blobFromImage(square, 1/255., swapRB=True))
                    boxes = decode(self.net.forward(), bounds)
                except (cv2.error, ValueError, IndexError):
                    self.net = None
            if self.net is None:
                x, y, w, h = bounds
                boxes = classical.detect(square[y:y+h, x:x+w])
            backend = self.backend
        return {"detections": boxes, "backend": backend,
                "inference_ms": round(1000 * (time.perf_counter()-start), 2)}


@lru_cache(maxsize=1)
def detector():
    return Detector()
