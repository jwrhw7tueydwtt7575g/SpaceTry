import base64
import hashlib

import cv2
import numpy as np
from fastapi.testclient import TestClient

from spaceforge_mvp.mission.sessions import SessionManager
from spaceforge_mvp.mission.vision import CLASSES, MODELS
from spaceforge_mvp.mission.vision.detector import Detector
from spaceforge_mvp.mission.vision.synth_dataset import sample
from spaceforge_mvp.web.server import create_app


def test_damaged_model_card_does_not_block_classical_backend(tmp_path, monkeypatch):
    monkeypatch.setattr("spaceforge_mvp.mission.vision.detector.MODELS", tmp_path)
    detector = Detector(tmp_path / "missing.onnx")
    for contents in ("{", "[]"):
        (tmp_path / "model_card.json").write_text(contents)
        assert detector.metadata() == {"classes": list(CLASSES), "backend": "classical", "model": None}


def test_unavailable_opencv_keeps_missions_usable(tmp_path, monkeypatch):
    monkeypatch.setattr("spaceforge_mvp.web.vision.cv2", None)
    client = TestClient(create_app(SessionManager(tmp_path)))
    response = client.post("/api/vision/detect", json={"image_base64": "AAAA"})
    assert response.status_code == 503
    assert response.json()["detail"] == "Vision unavailable"
    assert client.post("/api/preview", json={"spec": {"goal_type": "docking"}}).status_code == 200


def test_missing_weights_and_jpeg_validation(tmp_path):
    image = np.zeros((180, 320, 3), dtype=np.uint8)
    cv2.circle(image, (245, 70), 16, (160, 173, 184), -1)
    result = Detector(tmp_path / "absent.onnx").detect(image)
    assert result["backend"] == "classical"
    assert result["detections"][0]["label"] == "asteroid"
    assert result["detections"][0]["x"] > .65
    client = TestClient(create_app(SessionManager(tmp_path)))
    path = "/api/vision/detect"
    for value in ("%", "AAAA", "data:image/jpeg;base64,/9j/2Q=="):
        assert client.post(path, json={"image_base64": value}).status_code == 400
    assert client.post(path, json={"image_base64": "A"*2_000_004}).status_code == 413
    assert client.post(path, json={"image_base64": "A"*2_100_000}).status_code == 413
    assert not list(tmp_path.iterdir())


def test_exported_model_runs_in_opencv(tmp_path):
    client = TestClient(create_app(SessionManager(tmp_path)))
    metadata = client.get("/api/vision/model").json()
    assert metadata["classes"] == list(CLASSES)
    assert metadata["backend"] == "onnx"
    assert metadata["model"]["sha256"] == hashlib.sha256((MODELS / "asteroid_yolo.onnx").read_bytes()).hexdigest()
    labels = set()
    for category in CLASSES:
        image, _ = sample(21, category)
        value = base64.b64encode(cv2.imencode(".jpg", image)[1]).decode()
        response = client.post("/api/vision/detect", json={"image_jpeg_base64": value, "source": "replay",
                                                         "width": 320, "height": 320})
        assert response.status_code == 200
        data = response.json()
        assert data["backend"] == "onnx"
        assert data["inference_ms"] >= 0
        for box in data["detections"]:
            labels.add(box["label"])
            assert 0 < box["confidence"] <= 1
            assert 0 <= box["x"] < box["x"]+box["w"] <= 1
            assert 0 <= box["y"] < box["y"]+box["h"] <= 1
    assert labels and labels <= set(CLASSES)
