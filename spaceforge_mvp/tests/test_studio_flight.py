"""Mission Studio contracts across parsing, preview, flight and model reload."""
from fastapi.testclient import TestClient
import numpy as np
import pytest

from spaceforge_mvp.mission import MissionSpec, build_scene, validate_spec, llm
from spaceforge_mvp.mission.avatars import AVATARS, DEFAULTS
from spaceforge_mvp.mission.docking import first_contact
from spaceforge_mvp.mission.env import MissionEnv
from spaceforge_mvp.mission.sessions import SessionManager
from spaceforge_mvp.mission.trainer import downsample_frames
from spaceforge_mvp.web.server import create_app


def test_designs_are_cosmetic_and_old_specs_load():
    assert len(AVATARS) >= 8
    for rocket_type, default in DEFAULTS.items():
        assert validate_spec(MissionSpec.from_dict({"rocket_type": rocket_type})).avatar == default
    baseline = None
    for key, design in AVATARS.items():
        assert key == design["id"]
        assert len(design["stage_proportions"]) == 3
        assert set(design["rocket_types"]) == set(DEFAULTS)
        env = MissionEnv(MissionSpec(avatar=key, time_limit_s=15))
        obs = env.step(np.array([1., 0.]))[0]
        if baseline is None:
            baseline = obs
        np.testing.assert_array_equal(obs, baseline)


@pytest.mark.parametrize("prompt,avatar", [("retro capsule", "pipit"), ("heavy industrial", "kiln"),
                                            ("white sleek rocket", "alba")])
def test_offline_designs(monkeypatch, prompt, avatar):
    monkeypatch.setattr(llm, "_call_commandcode", lambda _: (_ for _ in ()).throw(llm.LLMError("offline")))
    monkeypatch.setenv("CMD_API_ENDPOINT", "https://invalid.example")
    assert llm._llm_config()["endpoint"] == llm.DEFAULT_ENDPOINT
    parsed = llm.parse_prompt(f"Dock with the station in a {prompt} with 3 asteroid fields, "
                              "engine failure at 60s and a solar storm near the end")
    spec = parsed["params"]
    assert spec["avatar"] == avatar
    assert any(AVATARS[avatar]["name"] in text for text in spec["assumptions"])
    assert spec["goal_type"] == "docking"
    assert len(spec["hazards"]["asteroids"]) == 3
    assert spec["hazards"]["engine_failure_time_s"] == 60
    assert spec["hazards"]["solar_storm_timing"] == "late"


def test_timed_hazard_matches_blueprint_and_runs_twice():
    windows = [{"type": "engine_failure", "start_s": t, "end_s": t+2} for t in (4, 10)]
    scene = build_scene(MissionSpec(time_limit_s=20, hazard_timeline=windows))
    env = MissionEnv(scene=scene)
    assert [event["start_s"] for event in scene.hazard_schedule["timeline"]] == [4, 10]
    failures = []
    for step in range(14):
        env.step(np.array([1., 0.]))
        if env.sim.engine_failed:
            failures.append(step)
    assert failures == [4, 5, 10, 11]
    assert build_scene(MissionSpec(target="landing", landing_precision_m=15)).landing_limits["pad_radius_m"] == 15


def test_docking_preview_train_and_reopen(tmp_path, monkeypatch):
    monkeypatch.setenv("MISSION_TRAIN_PACE", "0")
    mgr = SessionManager(tmp_path)
    client = TestClient(create_app(mgr))
    spec = {"avatar": "vesper", "rocket_livery": {"primary": "#441122", "accent": "invalid"},
            "goal_type": "docking", "episodes": 12, "seed": 7, "skybox_theme": "dawn"}
    plan = client.post("/api/preview", json={"spec": spec}).json()
    assert plan["station"]["max_speed_mps"] == .1
    assert plan["avatar"]["primary"] == "#441122"
    assert plan["spec"]["rocket_livery"] == {"primary": "#441122"}
    assert plan["nominal_path"][0]["t"] == 0
    assert not mgr.list_sessions()
    run = client.post("/api/sessions", json={"spec": plan["spec"]}).json()
    assert run["scene"] == plan
    session = mgr.get(run["id"])
    session._thread.join(40)
    assert session.status == "complete", session.error
    assert {ep["outcome"] for ep in session.episodes} == {"docked", "station_collision"}
    assert session.report["mission"]["avatar"] == spec["avatar"]
    replay = SessionManager(tmp_path).replay_model(run["id"])
    assert replay["spec"] == plan["spec"]
    assert replay["result"]["final"]["speed"] < .1
    assert replay["result"]["reward"] == session.best["reward"]
    assert first_contact(np.array([-1., 0.]), np.array([19., 0.])) == pytest.approx(.025)


def test_quick_starts_and_display_preferences_offline():
    landing = llm.parse_prompt(
        "Land a lightweight lunar lander on the Moon within 100 m of the landing pad. Train for 36 attempts.",
        offline=True,
    )["params"]
    assert (landing["goal_type"], landing["target"], landing["rocket_type"]) == ("landing", "moon", "light")
    assert (landing["avatar"], landing["landing_precision_m"], landing["episodes"]) == ("cairn", 100, 36)
    spec = llm.parse_prompt(
        "Earth orbit insertion with audio, top-down camera, 16 small asteroids. Try 24 flights.", offline=True,
    )["params"]
    assert spec["goal_type"] == "orbit_insertion"
    assert spec["camera_default"] == "top" and spec["sound_enabled"]
    assert spec["hazards"]["asteroids"] == [{"count": 16, "size": "small", "speed_mps": 120.}]
    assert spec["episodes"] == 24
    assert llm.parse_prompt("Stop the engine", offline=True)["params"]["camera_default"] == "chase"
    parsed = llm.normalize_mission_dict({"hazards": {"wind": "false", "fuel_leak": "true"}}, "Launch", "commandcode")
    assert parsed.hazards.fuel_leak and not parsed.hazards.wind


def test_blueprint_cues_and_cutaway_use_the_reference_flight():
    for goal in ("orbit", "docking", "landing", "orbit_insertion"):
        data = build_scene(MissionSpec(goal_type=goal, rocket_type="heavy")).public_dict()
        assert data["nominal_path"][-1]["t"] == data["nominal_duration_s"]
        assert all(cue["t"] <= data["nominal_duration_s"] for cue in data["camera_cues"])
        assert all(len(frame["tanks"]) == 3 for frame in data["nominal_path"])
        assert data["nominal_path"][0]["tanks"] == [1., 1., 1.]


def test_trace_keeps_both_sides_of_short_failures_and_staging():
    frames = [{"t": i, "flags": [int(i == 61)], "stage": 1 if i < 193 else 2} for i in range(601)]
    trace = downsample_frames(frames)
    times = [frame["t"] for frame in trace]
    assert len(times) == len(set(times)) == 96
    assert times == sorted(times)
    assert {0, 60, 61, 62, 192, 193, 600} <= set(times)
    assert downsample_frames(frames, 2) == [frames[0], frames[-1]]
