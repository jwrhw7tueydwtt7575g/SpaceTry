"""Detector interfaces and deterministic/mock/optional YOLO implementations."""
from typing import Optional, Protocol
import numpy as np
from .contracts import Detection

class Detector(Protocol):
    def detect(self, image: np.ndarray, stamp_ns: int, frame_id: str) -> Optional[Detection]: ...

class DeterministicMockDetector:
    """Returns a configured detection; ideal for synthetic and unit tests."""
    def __init__(self, pixel_points=None, confidence: float = 1.0, point_confidence=None, class_id="target"):
        self.pixel_points = None if pixel_points is None else tuple(tuple(float(v) for v in p) for p in pixel_points)
        self.confidence = float(confidence)
        self.point_confidence = point_confidence
        self.class_id = class_id

    def detect(self, image, stamp_ns, frame_id):
        del image
        if self.pixel_points is None: return None
        points = self.point_confidence or tuple(self.confidence for _ in self.pixel_points)
        return Detection(self.pixel_points, tuple(float(v) for v in points), self.confidence, int(stamp_ns), frame_id, self.class_id)

class BlobKeypointDetector:
    """Finds bright marker dots (e.g. lit markers on the target) and orders them like the CAD keypoints.

    The image is thresholded, connected components are measured, and the
    ``len(keypoints)`` largest components above ``min_area_px`` become the
    keypoints. They are matched to the CAD order by angle around their centroid:
    the CAD points' x/y (camera-optical convention, x right, y down, as seen
    with the target facing the camera) give the expected angular order, and the
    cyclic shift with the smallest angle error is chosen. This assumes the
    target's roll relative to the camera is within half the angular spacing of
    the markers (45 degrees for four corners). Needs OpenCV.
    """

    def __init__(self, keypoints, threshold: int = 200, min_area_px: int = 1):
        try:
            import cv2  # noqa: F401
        except ImportError as exc:
            raise RuntimeError("opencv is required for BlobKeypointDetector") from exc
        points = np.asarray(keypoints.points_m, dtype=np.float64)
        centered = points[:, :2] - points[:, :2].mean(axis=0)
        self._cad_angles = np.arctan2(centered[:, 1], centered[:, 0])
        self.count = len(points)
        self.threshold = int(threshold)
        self.min_area_px = int(min_area_px)

    def detect(self, image, stamp_ns, frame_id):
        import cv2
        gray = np.asarray(image)
        if gray.ndim == 3:
            gray = gray.mean(axis=2)
        mask = (gray >= self.threshold).astype(np.uint8)
        n, _, stats, centroids = cv2.connectedComponentsWithStats(mask, connectivity=8)
        blobs = [(stats[i, cv2.CC_STAT_AREA], centroids[i]) for i in range(1, n)
                 if stats[i, cv2.CC_STAT_AREA] >= self.min_area_px]
        if len(blobs) < self.count:
            return None
        blobs.sort(key=lambda b: -b[0])
        pts = np.asarray([c for _, c in blobs[:self.count]], dtype=np.float64)
        rel = pts - pts.mean(axis=0)
        angles = np.arctan2(rel[:, 1], rel[:, 0])
        cad_order = np.argsort(self._cad_angles)
        blob_order = np.argsort(angles)
        best = None
        for shift in range(self.count):
            assigned = np.roll(blob_order, shift)
            diff = np.angle(np.exp(1j * (angles[assigned] - self._cad_angles[cad_order])))
            cost = float(np.sum(np.abs(diff)))
            if best is None or cost < best[0]:
                best = (cost, assigned)
        ordered = np.empty_like(pts)
        ordered[cad_order] = pts[best[1]]
        confidence = 1.0
        return Detection(tuple(map(tuple, ordered.tolist())), (confidence,) * self.count, confidence, int(stamp_ns), frame_id)


class YOLOv8Detector:
    """Optional adapter; model loading is deferred until this class is used."""
    def __init__(self, model_path: str, keypoint_count: int):
        try:
            from ultralytics import YOLO
        except ImportError as exc: raise RuntimeError("ultralytics is required for YOLOv8Detector") from exc
        self.model = YOLO(model_path); self.keypoint_count = keypoint_count

    def detect(self, image, stamp_ns, frame_id):
        results = self.model.predict(image, verbose=False)
        if not results or getattr(results[0], "keypoints", None) is None: return None
        keypoints = results[0].keypoints.xy[0].cpu().numpy()
        if len(keypoints) != self.keypoint_count: return None
        confidence = float(results[0].keypoints.conf[0].mean().cpu().item()) if results[0].keypoints.conf is not None else 0.0
        return Detection(tuple(map(tuple, keypoints)), tuple([confidence] * len(keypoints)), confidence, int(stamp_ns), frame_id)

def synthetic_target_image(width: int, height: int, pixel_points, radius: int = 2):
    """Create a deterministic grayscale test image with bright keypoint dots."""
    image = np.zeros((height, width), dtype=np.uint8)
    for x, y in pixel_points:
        cx, cy = int(round(x)), int(round(y))
        image[max(0, cy-radius):min(height, cy+radius+1), max(0, cx-radius):min(width, cx+radius+1)] = 255
    return image
