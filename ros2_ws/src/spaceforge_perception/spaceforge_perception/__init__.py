"""Detector-to-pose perception data contracts."""
from .contracts import CameraCalibration, Detection, DetectionStatus, PoseEstimate, TargetKeypoints
from .detectors import BlobKeypointDetector, DeterministicMockDetector, YOLOv8Detector
from .pipeline import PerceptionPipeline, synthetic_target_image
from .pnp import FixedPoseSolver, OpenCVPnPSolver, rotation_to_quaternion, transform_pose

__all__ = [
    "CameraCalibration", "Detection", "DetectionStatus", "PoseEstimate", "TargetKeypoints",
    "BlobKeypointDetector", "DeterministicMockDetector", "YOLOv8Detector", "PerceptionPipeline",
    "FixedPoseSolver", "OpenCVPnPSolver", "rotation_to_quaternion", "transform_pose", "synthetic_target_image",
]
