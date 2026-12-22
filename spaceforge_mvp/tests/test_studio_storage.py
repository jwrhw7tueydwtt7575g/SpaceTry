"""Saved runs, offline highlights, cancellation and strict request validation."""
import json
import time

from fastapi.testclient import TestClient
from PIL import Image
import pytest

from spaceforge_mvp.mission import MissionSpec, videos
from spaceforge_mvp.mission.sessions import SessionManager
from spaceforge_mvp.web.server import create_app


def complete(manager):
    session = manager.create_session(MissionSpec(episodes=6, goal_type="docking"), pace_s=0)
    session._thread.join(30)
    assert session.status == "complete", session.error
    return session


def test_highlights_persist_with_replay_and_can_be_served(tmp_path):
    s = complete(SessionManager(tmp_path))
    base = f"/api/sessions/{s.id}"
    saved = json.loads((s.session_dir() / "session.json").read_text())
    assert all("frames" not in episode for episode in saved["episodes"])
    mgr = SessionManager(tmp_path)
    client = TestClient(create_app(mgr))
    meta = client.get(base + "/videos").json()["videos"]
    assert meta == saved["videos"] == saved["report"]["videos"]
    assert {v["label"] for v in meta} == {"Best success", "Worst failure"}
    assert meta[0]["attempt"] == s.best["attempt"]
    assert meta[1]["reward"] == min(e["reward"] for e in s.episodes if not e["success"])
    for clip in meta:
        movie = client.get(base + "/videos/" + clip["name"])
        assert movie.status_code == 200 and movie.headers["content-type"] == clip["mime_type"]
        if clip["mime_type"] == "video/mp4":
            assert movie.content[4:8] == b"ftyp"
            partial = client.get(base + "/videos/" + clip["name"], headers={"Range": "bytes=0-49"})
            assert partial.status_code == 206 and len(partial.content) == 50
        else:
            assert movie.content.startswith(b"GIF")
        assert client.get(base + "/videos/" + clip["thumbnail"]).content[:2] == b"\xff\xd8"
    extra = next(i for i in range(1, 7) if i not in {v["attempt"] for v in meta})
    assert client.get(base + f"/episodes/{extra}").json()["frames"] == s.episode(extra)["frames"]
    clip = client.post(base + f"/episodes/{extra}/video").json()
    assert clip == client.post(base + f"/episodes/{extra}/video").json()
    assert len(SessionManager(tmp_path).get(s.id).videos) == 3
    assert client.post(base + "/episodes/0/video").status_code == 404
    assert client.post(base + "/improvements", json={"ids": ["not_an_option"]}).status_code == 409
    assert client.delete(base).json()["deleted"] == s.id
    assert not SessionManager(tmp_path).list_sessions()
    assert client.get(base).status_code == 404


def test_only_listed_regular_media_in_run_can_be_opened_or_deleted(tmp_path):
    mgr = SessionManager(tmp_path)
    session = complete(mgr)
    api = TestClient(create_app(mgr))
    base = f"/api/sessions/{session.id}"
    folder = session.session_dir() / "videos"
    sentinel = tmp_path / "unrelated"
    sentinel.write_text("private")
    for name in ("session.json", "attempt-24.mp4", "%2E%2E%2Fsession.json", ".env", "report.json"):
        assert api.get(base + "/videos/" + name).status_code == 404
    clip = session.videos[0]["name"]
    (folder / clip).unlink()
    (folder / clip).symlink_to(sentinel)
    assert api.get(base + "/videos/" + clip).status_code == 404
    assert api.delete(base).status_code == 409
    assert sentinel.read_text() == "private"
    (folder / clip).unlink()
    (session.session_dir() / "notes").write_text("unrelated")
    assert api.delete(base).status_code == 409
    assert api.delete("/api/sessions/unknown").status_code == 404


def test_encoder_absent_creates_a_real_animation(tmp_path, monkeypatch):
    def absent(*args):
        raise ImportError

    monkeypatch.setattr(videos, "_write_mp4", absent)
    session = complete(SessionManager(tmp_path))
    assert session.videos
    for item in session.videos:
        assert item["mime_type"] == "image/gif"
        with Image.open(session.video_path(item["name"])) as image:
            assert image.is_animated and image.n_frames >= 25
    assert not list(session.session_dir().rglob(".encoding-*"))


def test_stop_wakes_thread_and_preserves_only_finished_attempts(tmp_path):
    mgr = SessionManager(tmp_path)
    client = TestClient(create_app(mgr))
    s = mgr.create_session(MissionSpec(episodes=20, goal_type="docking"), pace_s=15)
    base = f"/api/sessions/{s.id}"
    with client.websocket_connect(base + "/stream") as stream:
        assert stream.receive_json()["type"] == "hello"
        until = time.monotonic() + 8
        while not s.episodes and time.monotonic() < until:
            time.sleep(.01)
        assert client.delete(base).status_code == 409
        assert client.post(base + "/episodes/1/video").status_code == 409
        status = client.post(base + "/cancel").json()
        assert status["status"] == "cancelled" and not status["has_model"]
        while (event := stream.receive_json())["type"] != "cancelled":
            assert event["type"] in ("episode", "status")
    assert len(s.episodes) == 1 and not s._thread.is_alive()
    assert not (s.session_dir() / "model.json").exists()
    loaded = SessionManager(tmp_path).get(s.id)
    assert loaded.status == "cancelled" and len(loaded.episode(1)["frames"]) > 2
    assert client.post(base + "/episodes/1/video").status_code == 200
    assert not list(tmp_path.rglob("*.tmp"))
    assert client.delete(base).status_code == 200


def test_bounded_event_history_returns_resync(tmp_path):
    manager = SessionManager(tmp_path)
    s = manager.create_session(MissionSpec(episodes=1), pace_s=0)
    s.cancel()
    s._thread.join(3)
    for i in range(50):
        s.emit({"type": "test", "index": i})
    assert len(s.events) == 16
    events, cursor = s.wait_events(0, 0)
    assert events[0]["type"] == "hello" and cursor == s.event_index
    assert s.wait_events(cursor-1, 0)[0][0]["index"] == 49


@pytest.mark.parametrize("bad", [{"mods": 4}, {"hazards": {"asteroids": ["bad"]}},
                                 {"hazard_timeline": [{"type": "unknown"}]}, {"target": "nonsense"},
                                 {"payload_kg": "nan"}, {"hazards": {"engine_failure": "bad"}}])
def test_reject_malformed_mission_before_training(bad, tmp_path):
    api = TestClient(create_app(SessionManager(tmp_path)))
    assert api.post("/api/sessions", json={"spec": bad}).status_code in (400, 422)
    assert not list(tmp_path.iterdir())


def test_old_aliases_and_limits(tmp_path):
    api = TestClient(create_app(SessionManager(tmp_path)))
    spec = {"hazards": {"asteroid_fields": {"count": 55555, "speed": 91}, "engine_failure": True,
                         "engine_failure_time_s": 99, "wind": "false"}, "time_limit_s": 30}
    response = api.post("/api/preview", json={"spec": spec})
    assert response.status_code == 200
    hazards = response.json()["spec"]["hazards"]
    assert not hazards["wind"] and hazards["engine_failure_time_s"] == 29
    assert hazards["asteroids"] == [{"speed_mps": 91., "count": 60, "size": "medium"}]


def test_restart_recovers_traces_since_last_generation(tmp_path):
    from spaceforge_mvp.mission.scene import build_scene
    from spaceforge_mvp.mission.sessions import Session

    spec = MissionSpec(goal_type="docking", episodes=12)
    session = Session("run_20261222_123456_abcdef", spec, build_scene(spec))
    session.runs_dir = tmp_path
    session.initialize()
    for attempt, reward in enumerate((4., 6., 3.), 1):
        summary = {"attempt": attempt, "reward": reward, "success": False}
        session.save_episode({**summary, "frames": [{"t": 0}]}, summary)
    manager = SessionManager(tmp_path)
    assert manager.list_sessions()[0]["episodes"] == 3
    snapshot = manager.get(session.id).snapshot()
    assert snapshot["status"] == "cancelled" and not snapshot["has_model"]
    assert snapshot["curve"]["rewards"] == [4., 6., 3.]
    assert snapshot["best"]["attempt"] == 2
