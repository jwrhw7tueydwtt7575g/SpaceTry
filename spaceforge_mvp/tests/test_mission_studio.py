"""Tests for the Mission Studio layer: params, physics, env, training, API."""
from __future__ import annotations

import time

import numpy as np
import pytest

from spaceforge_mvp.mission.bodies import BODIES
from spaceforge_mvp.mission.env import MissionEnv
from spaceforge_mvp.mission.llm import (
    LLMError,
    normalize_mission_dict,
    parse_prompt,
)
from spaceforge_mvp.mission.params import (
    AsteroidField,
    HazardsConfig,
    MissionSpec,
    validate_spec,
)
from spaceforge_mvp.mission.physics import MissionSim, reference_action
from spaceforge_mvp.mission.policies import FlightPolicy, policy_space_for_scene, run_policy_episode
from spaceforge_mvp.mission.report import apply_recommendations
from spaceforge_mvp.mission.scene import AsteroidState, build_scene
from spaceforge_mvp.mission.sessions import SessionManager

EXAMPLE_HAZARDS = HazardsConfig(
    asteroids=[AsteroidField(8, "medium", 120)] * 3,
    engine_failure=True,
    engine_failure_time_s=60.0,
    solar_storm=True,
)


def _wait_complete(session, timeout=90.0):
    end = time.time() + timeout
    while session.status in ("queued", "training") and time.time() < end:
        time.sleep(0.05)
    assert session.status == "complete", f"session ended as {session.status}: {session.error}"


# ------------------------------------------------------------------ params / llm
def test_validate_spec_clamps_and_resolves_mission_kinds():
    spec = MissionSpec(
        mission_type="WAT",
        target="moon",
        rocket_type="heavy",
        fuel_pct=240,
        payload_kg=-50,
        episodes=999,
        time_limit_s=5,
        hazards=HazardsConfig(
            asteroids=[AsteroidField(200, "giant", 9999)],
            engine_failure=True,
        ),
        difficulty="normal",
    )
    # normalise mission type first so validate can compare enums
    spec.mission_type = "launch"
    validate_spec(spec)
    assert spec.fuel_pct == 100.0
    assert spec.payload_kg == 0.0
    assert spec.episodes == 300
    assert spec.time_limit_s == 15.0
    assert spec.hazards.asteroids[0].count == 60
    assert spec.hazards.asteroids[0].size == "medium"
    assert spec.hazards.asteroids[0].speed_mps == 1000.0
    assert spec.resolved_kind() == "transfer"
    assert spec.resolved_body() == "moon"

    landing = validate_spec(MissionSpec(mission_type="landing", target="landing"))
    assert landing.resolved_kind() == "landing"
    assert landing.resolved_altitude_km() is None
    assert landing.resolved_time_limit_s() == 130.0


def test_offline_fallback_parser_extracts_example_mission(monkeypatch):
    import spaceforge_mvp.mission.llm as llm

    monkeypatch.setattr(llm, "_call_commandcode", lambda prompt: (_ for _ in ()).throw(LLMError("offline")))
    result = parse_prompt(
        "Launch a rocket to orbit, 3 asteroid fields on the way, engine failure at 60 s, solar storm near the end."
    )
    assert result["provider"] == "offline-fallback"
    params = result["params"]
    assert params["mission_type"] == "launch"
    assert params["target"] == "orbit"
    assert params["rocket_type"] == "medium"
    assert len(params["hazards"]["asteroids"]) == 3
    assert all(f["count"] == 8 and f["size"] == "medium" for f in params["hazards"]["asteroids"])
    assert params["hazards"]["engine_failure"] is True
    assert params["hazards"]["engine_failure_time_s"] == 60.0
    assert params["hazards"]["solar_storm"] is True
    assert params["hazards"]["solar_storm_timing"] == "late"
    assert params["episodes"] == 48
    assert result["assumptions"]


def test_llm_json_normalisation_uses_provider_and_records_assumptions():
    raw = {
        "mission_type": "landing",
        "target": "moon",
        "rocket_type": "light",
        "fuel_pct": 80,
        "payload_kg": 250,
        "hazards": {"asteroids": [], "wind": True},
        "difficulty": "hard",
        "episodes": 20,
        "assumptions": ["Assumed a light lunar lander."],
    }
    spec = normalize_mission_dict(raw, "Land on the Moon", "commandcode:test")
    assert spec.resolved_kind() == "landing"
    assert spec.resolved_body() == "moon"
    assert spec.hazards.wind is True
    assert spec.difficulty == "hard"
    assert any("light lunar lander" in a for a in spec.assumptions)
    assert any("Goal: land softly on Moon" in a for a in spec.assumptions)


# ------------------------------------------------------------------ physics / scene / env
def test_reference_pilot_solves_launch_and_landing():
    spec = validate_spec(MissionSpec())
    scene = build_scene(spec)
    env = MissionEnv(scene=scene)
    env.reset(seed=0)
    for _ in range(env.max_steps):
        action, _ = reference_action(env.sim)
        _, _, terminated, truncated, info = env.step(action)
        if terminated or truncated:
            break
    assert info["success"] is True
    assert info["outcome"] == "orbit_achieved"

    landing_spec = validate_spec(MissionSpec(mission_type="landing", target="landing", rocket_type="light"))
    landing_scene = build_scene(landing_spec)
    env = MissionEnv(scene=landing_scene)
    env.reset(seed=0)
    for _ in range(env.max_steps):
        action, _ = reference_action(env.sim)
        _, _, terminated, truncated, info = env.step(action)
        if terminated or truncated:
            break
    assert info["success"] is True
    assert info["outcome"] == "landed"


def test_scene_builds_asteroids_hazards_and_public_payload():
    spec = validate_spec(MissionSpec(hazards=EXAMPLE_HAZARDS, episodes=12))
    scene = build_scene(spec)
    public = scene.public_dict()
    assert len(public["asteroids"]) == 24
    assert len(public["debris"]) == 0
    schedule = public["hazard_schedule"]
    assert schedule["engine_failure"] is True
    assert schedule["engine_failure_time_s"] == 60.0
    assert schedule["engine_failure_duration_s"] == pytest.approx(6.0)
    assert schedule["storm_window"][0] > schedule["storm_window"][1] * 0.5
    assert public["goal"]["type"] == "orbit"
    assert public["body"]["key"] == "earth"
    assert public["rocket"]["stage_count"] == 2
    # debris hazard adds small particles
    debris_spec = validate_spec(
        MissionSpec(hazards=HazardsConfig(debris=True, sensor_failure=True, fuel_leak=True, wind=True), episodes=5)
    )
    debris_public = build_scene(debris_spec).public_dict()
    assert len(debris_public["debris"]) == 28
    assert debris_public["hazard_schedule"]["sensor_window"] is not None
    assert debris_public["hazard_schedule"]["fuel_leak_rate_kg_s"] > 0


def test_engine_failure_and_fuel_leak_affect_physics():
    spec = validate_spec(
        MissionSpec(
            hazards=HazardsConfig(engine_failure=True, engine_failure_time_s=5.0, fuel_leak=True),
            time_limit_s=30.0,
            rocket_type="light",
        )
    )
    body = BODIES["earth"]
    sim = MissionSim(spec, body)
    for _ in range(5):
        sim.step(1.0, 0.0, dt=1.0)
    assert sim.engine_failed is False
    sim.step(1.0, 0.0, dt=1.0)  # starts at t=5, inside the failure window
    assert sim.engine_failed is True
    assert sim.thrust_n == 0.0
    assert any(ev["type"] == "engine_failure" for ev in sim.events)
    # leak drains propellant even without burning
    before = sum(sim.fuel)
    sim.step(0.0, 0.0, dt=1.0)
    assert sum(sim.fuel) < before
    # engine restarts after the failure window
    for _ in range(8):
        sim.step(1.0, 0.0, dt=1.0)
    assert sim.engine_failed is False


def test_asteroid_collision_damages_hull_and_env_reports_causes():
    spec = validate_spec(MissionSpec(rocket_type="medium", episodes=4))
    scene = build_scene(spec)
    scene.asteroids = [
        AsteroidState(
            id="test_rock",
            kind="asteroid",
            field_index=0,
            size="medium",
            radius_m=80.0,
            pos0=(0.0, BODIES["earth"].radius_m + 30.0),
            vel=(0.0, 0.0),
            damage=0.6,
            base_damage=0.6,
        )
    ]
    env = MissionEnv(scene=scene)
    obs, info = env.reset(seed=0)
    assert obs.shape == (MissionEnv.OBS_DIM,)
    assert env.action_space.shape == (2,)
    events = []
    result = None
    for _ in range(5):
        obs, reward, terminated, truncated, info = env.step(np.array([1.0, 0.0], dtype=np.float32))
        events.extend(info.get("events") or [])
        result = info
        if terminated or truncated:
            break
    assert result is not None
    assert any(ev["type"] == "asteroid_collision" for ev in events)
    assert result["telemetry"]["health"] < 1.0
    assert isinstance(result["reward"], float)


# ------------------------------------------------------------------ policy / training / persistence
def test_policy_space_and_episode_replay_are_deterministic():
    spec = validate_spec(MissionSpec(mission_type="landing", target="landing", rocket_type="light"))
    scene = build_scene(spec)
    space = policy_space_for_scene(scene)
    policy = FlightPolicy(scene, space.initial_mean())
    first = run_policy_episode(scene, policy, seed=1, record_frames=True)
    second = run_policy_episode(scene, policy, seed=1, record_frames=True)
    assert first["outcome"] == second["outcome"]
    assert first["reward"] == second["reward"]
    assert len(first["frames"]) == len(second["frames"])
    model = policy.to_model()
    reloaded = FlightPolicy.from_model(scene, model)
    third = run_policy_episode(scene, reloaded, seed=1, record_frames=False)
    assert third["reward"] == first["reward"]


def test_training_session_saves_model_report_and_reloads(tmp_path):
    mgr = SessionManager(runs_dir=tmp_path)
    spec = validate_spec(
        MissionSpec(mission_type="landing", target="landing", rocket_type="light", episodes=12, seed=7)
    )
    session = mgr.create_session(spec, pace_s=0.0)
    _wait_complete(session)
    assert len(session.episodes) == 12
    directory = session.session_dir()
    assert (directory / "model.json").is_file()
    assert (directory / "report.json").is_file()
    assert (directory / "session.json").is_file()
    report = session.report
    assert report["mission"]["episodes_requested"] == 12
    assert report["curves"]["attempts"] == list(range(1, 13))
    assert report["final_performance"]["attempts"] == 12
    assert report["final_performance"]["successes"] >= 1
    assert report["final_performance"]["final_replay"]["success"] is True
    assert report["what_learned"]
    assert report["improvements"]
    assert report["failure_breakdown"]

    replay = mgr.replay_model(session.id)
    assert replay["result"]["success"] is True
    assert len(replay["result"]["frames"]) > 5
    assert replay["scene"]["body"]["key"] == "earth"

    # reload from disk
    mgr2 = SessionManager(runs_dir=tmp_path)
    assert any(s["id"] == session.id for s in mgr2.list_sessions())
    assert any(m["model_id"] == session.id for m in mgr2.list_models())
    assert mgr2.replay_model(session.id)["result"]["success"] is True

    # apply an improvement and compare
    rec_id = report["improvements"][0]["id"]
    child = mgr.apply_improvements(session.id, [rec_id], pace_s=0.0)
    _wait_complete(child)
    assert child.parent_id == session.id
    assert rec_id in child.spec.improvements
    assert child.report is not None
    new_spec = apply_recommendations(session.spec, report, [rec_id])
    assert new_spec.to_dict() != session.spec.to_dict()


def test_training_learns_hazardous_orbit_mission(tmp_path):
    mgr = SessionManager(runs_dir=tmp_path)
    spec = validate_spec(MissionSpec(hazards=EXAMPLE_HAZARDS, episodes=24, seed=7))
    session = mgr.create_session(spec, pace_s=0.0)
    _wait_complete(session)
    assert len(session.episodes) == 24
    report = session.report
    assert report["final_performance"]["successes"] >= 1
    assert report["final_performance"]["final_replay"]["success"] is True
    assert report["final_performance"]["final_replay"]["outcome"] == "orbit_achieved"
    # reward improves across generations
    first_gen = [e["reward"] for e in session.episodes if e["generation"] == 1]
    last_gen = [e["reward"] for e in session.episodes if e["generation"] == 2]
    assert np.mean(last_gen) > np.mean(first_gen)
    labels = {ev["label"] for ev in report["final_performance"]["final_replay"]["events"]}
    assert "Engine failure" in labels
    assert "Solar storm" in labels
    assert any(r["id"] in ("redundant_engines", "shield") for r in report["improvements"])


# ------------------------------------------------------------------ web API
def test_web_api_parse_train_replay_and_improve(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    import spaceforge_mvp.web.server as server
    from spaceforge_mvp.mission.params import HazardsConfig as HC  # noqa: F401

    monkeypatch.setenv("MISSION_TRAIN_PACE", "0")
    mgr = SessionManager(runs_dir=tmp_path)
    app = server.create_app(mgr)
    client = TestClient(app)

    assert client.get("/").status_code == 200
    assert client.get("/static/app.js").status_code == 200
    health = client.get("/api/health").json()
    assert health["ok"] is True

    def fake_parse(prompt):
        spec = validate_spec(
            MissionSpec(mission_type="landing", target="landing", rocket_type="light", episodes=6, prompt=prompt)
        )
        return {"params": spec.to_dict(), "assumptions": ["Assumed a light rocket"], "provider": "test", "summary": spec.summary_text()}

    monkeypatch.setattr(server, "parse_prompt", fake_parse)
    parsed = client.post("/api/parse", json={"prompt": "Land on Earth"}).json()
    assert parsed["params"]["target"] == "landing"
    assert parsed["assumptions"]

    created = client.post("/api/sessions", json={"spec": parsed["params"]})
    assert created.status_code == 200
    snapshot = created.json()
    sid = snapshot["id"]
    assert snapshot["scene"]["goal"]["type"] == "landing"

    end = time.time() + 60
    current = snapshot
    while current["status"] in ("queued", "training") and time.time() < end:
        time.sleep(0.05)
        current = client.get(f"/api/sessions/{sid}").json()
    assert current["status"] == "complete"
    assert current["report"] is not None
    assert current["has_model"] is True

    models = client.get("/api/models").json()["models"]
    assert any(m["model_id"] == sid for m in models)
    replay = client.post(f"/api/models/{sid}/replay", json={"seed": 1})
    assert replay.status_code == 200
    result = replay.json()["result"]
    assert result["success"] is True
    assert len(result["frames"]) > 5

    episode = client.get(f"/api/sessions/{sid}/episodes/1")
    assert episode.status_code == 200
    assert "frames" in episode.json()

    with client.websocket_connect(f"/api/sessions/{sid}/stream") as ws:
        hello = ws.receive_json()
        assert hello["type"] == "hello"
        assert hello["snapshot"]["id"] == sid

    rec_ids = [r["id"] for r in current["report"]["improvements"][:1]]
    assert rec_ids
    improved = client.post(f"/api/sessions/{sid}/improvements", json={"ids": rec_ids})
    assert improved.status_code == 200
    child = improved.json()
    assert child["parent_id"] == sid
    assert rec_ids[0] in child["applied_improvements"]
    assert child["spec"]["improvements"] == rec_ids
