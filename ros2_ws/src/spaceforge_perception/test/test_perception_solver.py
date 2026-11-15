"""PnP solver correctness: attitude at any angle, non-coplanar keypoints, ambiguity, blob detector."""
import numpy as np
import pytest

from spaceforge_perception.contracts import CameraCalibration, Detection, DetectionStatus, TargetKeypoints
from spaceforge_perception.detectors import BlobKeypointDetector, synthetic_target_image
from spaceforge_perception.pipeline import PerceptionPipeline
from spaceforge_perception.pnp import OpenCVPnPSolver, classify_solutions, is_coplanar, rotation_to_quaternion

cv2 = pytest.importorskip("cv2")

CALIB = CameraCalibration(640, 480, (500, 0, 320, 0, 500, 240, 0, 0, 1), (0, 0, 0, 0, 0))
K = np.asarray(CALIB.K, dtype=float).reshape(3, 3)
SQUARE = TargetKeypoints(("a", "b", "c", "d"), ((-0.5, -0.5, 0), (0.5, -0.5, 0), (0.5, 0.5, 0), (-0.5, 0.5, 0)))


def _project(keypoints, rvec, tvec):
    pixels, _ = cv2.projectPoints(np.asarray(keypoints.points_m, dtype=float), np.asarray(rvec, float),
                                  np.asarray(tvec, float), K, np.zeros(5))
    return tuple(map(tuple, pixels.reshape(-1, 2).tolist()))


def _quat_angle_error(q, expected):
    return 2.0 * np.degrees(np.arccos(min(1.0, abs(float(np.dot(q, expected))))))


@pytest.mark.parametrize("axis", [(0, 0, 1), (1, 0, 0), (0, 1, 0), (1, 1, 1)])
@pytest.mark.parametrize("deg", [0, 30, 110, 150, 179])
def test_rotation_to_quaternion_any_angle(axis, deg):
    axis = np.asarray(axis, float) / np.linalg.norm(axis)
    rvec = axis * np.radians(deg)
    rotation, _ = cv2.Rodrigues(rvec)
    expected = np.concatenate([axis * np.sin(np.radians(deg) / 2), [np.cos(np.radians(deg) / 2)]])
    assert _quat_angle_error(rotation_to_quaternion(rotation), expected) < 1e-6


@pytest.mark.parametrize("deg", [30, 110, 150])
def test_solver_recovers_large_in_plane_rotations(deg):
    rvec = (0.0, 0.0, np.radians(deg))
    detection = Detection(_project(SQUARE, rvec, (0.1, 0.0, 5.0)), (1.0,) * 4, 1.0, 0, CALIB.camera_frame)
    pose = OpenCVPnPSolver().solve(SQUARE, detection, CALIB)
    assert pose.status is DetectionStatus.VALID
    expected = (0.0, 0.0, np.sin(np.radians(deg) / 2), np.cos(np.radians(deg) / 2))
    assert _quat_angle_error(pose.quaternion_xyzw, expected) < 0.5
    assert np.linalg.norm(np.asarray(pose.translation_m) - (0.1, 0.0, 5.0)) < 0.01


@pytest.mark.parametrize("count", [5, 6])
def test_non_coplanar_keypoints_solve_instead_of_crashing(count):
    points = ((-0.5, -0.5, 0), (0.5, -0.5, 0), (0.5, 0.5, 0), (-0.5, 0.5, 0), (0, 0, 0.4), (0.3, -0.2, -0.3))[:count]
    keypoints = TargetKeypoints(tuple("abcdef"[:count]), points)
    assert not is_coplanar(keypoints.points_m)
    rvec, tvec = (0.2, -0.1, 0.4), (0.3, -0.2, 6.0)
    pipeline = PerceptionPipeline(keypoints, CALIB, solver=OpenCVPnPSolver(), max_image_age_ns=10 ** 12,
                                  detector=__import__("spaceforge_perception").DeterministicMockDetector(_project(keypoints, rvec, tvec)))
    pose = pipeline.process(np.zeros((480, 640), np.uint8), 0, now_ns=1)
    assert pose.status is DetectionStatus.VALID
    assert np.linalg.norm(np.asarray(pose.translation_m) - tvec) < 0.01


def test_degenerate_detection_is_reported_not_raised():
    keypoints = TargetKeypoints(("a", "b", "c", "d", "e"), ((-0.5, -0.5, 0), (0.5, -0.5, 0), (0.5, 0.5, 0), (-0.5, 0.5, 0), (0, 0, 0.4)))
    same_pixel = ((320.0, 240.0),) * 5
    pose = OpenCVPnPSolver().solve(keypoints, Detection(same_pixel, (1.0,) * 5, 1.0, 0, CALIB.camera_frame), CALIB)
    assert pose.status in (DetectionStatus.INVALID_DETECTION, DetectionStatus.AMBIGUOUS_PNP)


def test_ambiguity_classification():
    near, far = (0.0, 0.0, 10.0), (0.0, 0.0, 12.0)
    assert classify_solutions([near], [0.5]) == "valid"
    assert classify_solutions([near, far], [0.10, 0.50]) == "valid"             # clear winner
    assert classify_solutions([near, far], [0.50, 0.55]) == "ambiguous"         # position disagrees by 20%
    assert classify_solutions([near, (0.0, 0.05, 10.0)], [0.50, 0.55]) == "attitude_ambiguous"


@pytest.mark.parametrize("roll_deg", [0, 20, -30])
def test_blob_detector_orders_markers_like_the_cad_points(roll_deg):
    truth_t = (0.2, -0.1, 4.0)
    pixels = _project(SQUARE, (0.0, 0.0, np.radians(roll_deg)), truth_t)
    image = synthetic_target_image(640, 480, pixels, radius=2)
    pipeline = PerceptionPipeline(SQUARE, CALIB, detector=BlobKeypointDetector(SQUARE), solver=OpenCVPnPSolver(),
                                  max_image_age_ns=10 ** 12)
    pose = pipeline.process(image, 0, now_ns=1)
    assert pose.status is DetectionStatus.VALID
    # Each detected marker is the right CAD point, to within the 1 px dot rendering.
    detected = np.asarray(pipeline.last_detection.pixel_points)
    assert np.max(np.linalg.norm(detected - np.asarray(pixels), axis=1)) < 1.0
    assert np.linalg.norm(np.asarray(pose.translation_m) - truth_t) < 0.05
    # Whole-pixel dots leave tilt weakly observable for a planar target facing the
    # camera; a wrong marker order would be off by 90 degrees or more.
    expected = (0.0, 0.0, np.sin(np.radians(roll_deg) / 2), np.cos(np.radians(roll_deg) / 2))
    assert _quat_angle_error(pose.quaternion_xyzw, expected) < 10.0


def test_blob_detector_reports_no_detection_on_an_empty_image():
    pipeline = PerceptionPipeline(SQUARE, CALIB, detector=BlobKeypointDetector(SQUARE), solver=OpenCVPnPSolver(),
                                  max_image_age_ns=10 ** 12)
    assert pipeline.process(np.zeros((480, 640, 3), np.uint8), 0, now_ns=1).status is DetectionStatus.NO_DETECTION
