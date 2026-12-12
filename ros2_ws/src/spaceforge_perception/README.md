# SpaceForge perception

Camera image to target pose. It never selects actions, calls a policy or applies safety rules.

- **Detector:** `BlobKeypointDetector` (default) finds bright marker dots, such as the four lit
  markers on the Gazebo target's face, and orders them like the CAD keypoints by angle around their
  centroid. That ordering assumes the target's roll relative to the camera is within half the
  marker spacing (45° for four corners). `YOLOv8Detector` takes a trained keypoint model
  (`detector:=yolov8 yolo_model:=...`; no weights ship with the repo). `DeterministicMockDetector`
  is for tests.
- **Solver:** OpenCV, IPPE for coplanar keypoints and SQPnP otherwise. Coplanar targets have two pose
  solutions. When both fit equally well and their positions differ by more than 5% of range, the
  result is `AMBIGUOUS_PNP`. When only the attitude differs, it is `VALID` with half the confidence.
  OpenCV errors become `INVALID_DETECTION`.
- **Statuses:** VALID, NO_DETECTION, AMBIGUOUS_PNP, BAD_CALIBRATION, STALE_IMAGE, INVALID_DETECTION,
  SOLVER_UNAVAILABLE, FRAME_ERROR.

Node topics: `image`, `camera_info` in; `target_pose`, `detections`, `debris`, `status` out. Images in
mono8, rgb8, bgr8, rgba8 or bgra8. Frames, timestamps and parameters are in `PERCEPTION_CONTRACT.md`.

Measured pose error (synthetic projections with Gaussian keypoint noise) is in `docs/results.md`.
Missed or swapped keypoints are not modelled there.
