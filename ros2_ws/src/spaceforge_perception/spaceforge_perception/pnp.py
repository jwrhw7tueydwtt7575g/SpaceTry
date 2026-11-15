"""OpenCV PnP backend and frame-transform helpers.

Solver choice follows the keypoint geometry: IPPE for coplanar keypoints (4 or
more), SQPnP otherwise (3 or more, no planarity needed). Coplanar targets have
two pose solutions; when both explain the pixels about equally well and their
positions disagree by more than ``AMBIGUITY_POSITION_FRACTION`` of the range,
the result is AMBIGUOUS_PNP instead of a coin flip. Solutions that agree on
position but differ in attitude are VALID with confidence scaled down.
Solver errors from OpenCV become INVALID_DETECTION, never an exception.
"""
import numpy as np
from .contracts import CameraCalibration, Detection, DetectionStatus, PoseEstimate, TargetKeypoints

#: Two solutions within this reprojection-error ratio are equally plausible.
AMBIGUITY_ERROR_RATIO = 1.2
#: Equally plausible solutions whose positions differ by more than this fraction of range are ambiguous.
AMBIGUITY_POSITION_FRACTION = 0.05


def _quat_multiply(a, b):
    ax, ay, az, aw = a; bx, by, bz, bw = b
    return (aw*bx + ax*bw + ay*bz - az*by, aw*by - ax*bz + ay*bw + az*bx, aw*bz + ax*by - ay*bx + az*bw, aw*bw - ax*bx - ay*by - az*bz)


def _quat_rotate(q, v):
    return np.asarray(_quat_multiply(_quat_multiply(q, (float(v[0]), float(v[1]), float(v[2]), 0.0)), (-q[0], -q[1], -q[2], q[3]))[:3])


def rotation_to_quaternion(rotation) -> tuple:
    """Unit quaternion (x, y, z, w) of a 3x3 rotation matrix, any angle (Shepperd's method)."""
    m = np.asarray(rotation, dtype=np.float64)
    trace = float(np.trace(m))
    diag = (m[0, 0], m[1, 1], m[2, 2])
    if trace >= max(diag):
        s = 2.0 * np.sqrt(1.0 + trace)
        q = ((m[2, 1] - m[1, 2]) / s, (m[0, 2] - m[2, 0]) / s, (m[1, 0] - m[0, 1]) / s, 0.25 * s)
    elif diag[0] >= diag[1] and diag[0] >= diag[2]:
        s = 2.0 * np.sqrt(1.0 + m[0, 0] - m[1, 1] - m[2, 2])
        q = (0.25 * s, (m[0, 1] + m[1, 0]) / s, (m[0, 2] + m[2, 0]) / s, (m[2, 1] - m[1, 2]) / s)
    elif diag[1] >= diag[2]:
        s = 2.0 * np.sqrt(1.0 + m[1, 1] - m[0, 0] - m[2, 2])
        q = ((m[0, 1] + m[1, 0]) / s, 0.25 * s, (m[1, 2] + m[2, 1]) / s, (m[0, 2] - m[2, 0]) / s)
    else:
        s = 2.0 * np.sqrt(1.0 + m[2, 2] - m[0, 0] - m[1, 1])
        q = ((m[0, 2] + m[2, 0]) / s, (m[1, 2] + m[2, 1]) / s, 0.25 * s, (m[1, 0] - m[0, 1]) / s)
    q = np.asarray(q, dtype=np.float64)
    q /= np.linalg.norm(q)
    if q[3] < 0.0:
        q = -q  # canonical sign: w >= 0
    return tuple(float(v) for v in q)


def transform_pose(pose: PoseEstimate, translation_m, quaternion_xyzw, output_frame: str) -> PoseEstimate:
    """Apply a fixed parent-frame transform to a pose without changing timestamp/confidence."""
    rotated = _quat_rotate(quaternion_xyzw, pose.translation_m)
    position = tuple((rotated + np.asarray(translation_m, dtype=np.float64)).tolist())
    orientation = _quat_multiply(quaternion_xyzw, pose.quaternion_xyzw)
    return PoseEstimate(position, orientation, pose.confidence, pose.latency_ns, pose.stamp_ns, output_frame, pose.status, pose.reprojection_error_px, pose.clock_warning)


def is_coplanar(points, tolerance: float = 1e-6) -> bool:
    pts = np.asarray(points, dtype=np.float64)
    centered = pts - pts.mean(axis=0)
    singular = np.linalg.svd(centered, compute_uv=False)
    return bool(singular[-1] <= tolerance * max(singular[0], 1e-12))


def classify_solutions(translations, errors) -> str:
    """'valid', 'attitude_ambiguous' or 'ambiguous' for solutions sorted by reprojection error."""
    if len(translations) < 2:
        return "valid"
    best, second = float(errors[0]), float(errors[1])
    if second > AMBIGUITY_ERROR_RATIO * max(best, 1e-6):
        return "valid"
    t0, t1 = np.asarray(translations[0], dtype=np.float64), np.asarray(translations[1], dtype=np.float64)
    spread = float(np.linalg.norm(t0 - t1)) / max(float(np.linalg.norm(t0)), 1e-9)
    return "ambiguous" if spread > AMBIGUITY_POSITION_FRACTION else "attitude_ambiguous"


class FixedPoseSolver:
    def __init__(self, pose: PoseEstimate): self.pose = pose
    def solve(self, keypoints, detection):
        del keypoints, detection
        return self.pose


class OpenCVPnPSolver:
    def solve(self, keypoints: TargetKeypoints, detection: Detection, calibration: CameraCalibration) -> PoseEstimate:
        try:
            import cv2
        except ImportError:
            return PoseEstimate.failure(DetectionStatus.SOLVER_UNAVAILABLE, detection.stamp_ns, detection.frame_id)
        if not calibration.validate():
            return PoseEstimate.failure(DetectionStatus.BAD_CALIBRATION, detection.stamp_ns, detection.frame_id)
        if not detection.validate(keypoints):
            return PoseEstimate.failure(DetectionStatus.INVALID_DETECTION, detection.stamp_ns, detection.frame_id)
        object_points = np.asarray(keypoints.points_m, dtype=np.float64)
        image_points = np.asarray(detection.pixel_points, dtype=np.float64)
        camera_matrix = np.asarray(calibration.K, dtype=np.float64).reshape(3, 3)
        distortion = np.asarray(calibration.distortion or (0.0,) * 5, dtype=np.float64)
        flags = cv2.SOLVEPNP_IPPE if is_coplanar(object_points) else cv2.SOLVEPNP_SQPNP
        try:
            count, rvecs, tvecs, errors = cv2.solvePnPGeneric(object_points, image_points, camera_matrix, distortion, flags=flags)
        except cv2.error:
            return PoseEstimate.failure(DetectionStatus.INVALID_DETECTION, detection.stamp_ns, calibration.camera_frame,
                                        confidence=detection.confidence)
        if not count:
            return PoseEstimate.failure(DetectionStatus.AMBIGUOUS_PNP, detection.stamp_ns, calibration.camera_frame, confidence=detection.confidence)
        errors = np.asarray(errors, dtype=np.float64).reshape(-1)
        order = np.argsort(errors)
        translations = [np.asarray(tvecs[i]).reshape(3) for i in order]
        verdict = classify_solutions(translations, errors[order])
        if verdict == "ambiguous":
            return PoseEstimate.failure(DetectionStatus.AMBIGUOUS_PNP, detection.stamp_ns, calibration.camera_frame, confidence=detection.confidence)
        best = int(order[0])
        rotation, _ = cv2.Rodrigues(rvecs[best])
        projected, _ = cv2.projectPoints(object_points, rvecs[best], tvecs[best], camera_matrix, distortion)
        error = float(np.mean(np.linalg.norm(projected.reshape(-1, 2) - image_points, axis=1)))
        confidence = float(np.clip(detection.confidence * np.exp(-error / 5.0), 0.0, 1.0))
        if verdict == "attitude_ambiguous":
            confidence *= 0.5  # position is sound; attitude could be either solution
        return PoseEstimate(tuple(float(v) for v in translations[0]), rotation_to_quaternion(rotation), confidence, 0,
                            detection.stamp_ns, calibration.camera_frame, DetectionStatus.VALID, error)
