"""Analytical geometry, external data consistency and end-to-end input contracts."""

import json
import numpy as np
import pytest
from fastapi.testclient import TestClient
from spaceforge_mvp.mission import encounters, llm
from spaceforge_mvp.mission.env import _approach
from spaceforge_mvp.mission.sessions import SessionManager
from spaceforge_mvp.web.server import create_app


def test_rectilinear_approach():
    start = np.array([-3.0, 4.0])
    end = np.array([7.0, 4.0])
    origin = np.zeros(2)
    assert _approach(start, end, origin, origin) == pytest.approx((4, 0.3, 100))
    assert _approach(start, start, origin, origin) == pytest.approx((5, 0, 0))
    assert _approach(end, 2 * end, origin, origin)[1] == 0
    states = np.array([[-3.0, 4.0, 0.0, 1.0, 0.0, 0.0], [7.0, 4.0, 0.0, 1.0, 0.0, 0.0]])
    assert encounters.closest(states, 10) == pytest.approx((3, 4, 1))
    with pytest.raises(ValueError):
        encounters.closest(states[::-1], 10)


def test_pinned_geocentric_reference():
    study = encounters.apophis()
    assert study["source"]["timescale"] == "TDB"
    assert len(study["samples"]) == 31
    assert study["tca_s"] == pytest.approx(972.743, abs=0.001)
    assert study["range_km"] == pytest.approx(38011.344, abs=0.001)
    assert study["cad_3sigma_km"][0] < study["range_km"] < study["cad_3sigma_km"][1]
    assert -117 < study["range_difference_m"] < -114
    assert abs(study["cadence_difference_m"]) < 0.01
    assert 22 < study["max_position_error_m"] < 23
    assert study["samples"][0]["position_error_m"] == 0


def test_encounter_api_and_integrity(tmp_path, monkeypatch):
    client = TestClient(create_app(SessionManager(tmp_path)))
    url = "/api/studies/apophis"
    assert client.get(url).json() == encounters.apophis()
    assert (
        client.post("/api/parse", json={"prompt": "Study Apophis"}).status_code == 422
    )
    monkeypatch.setattr(encounters, "SHA256", "0" * 64)
    encounters.apophis.cache_clear()
    assert client.get(url).status_code == 503


def test_prompt_and_screening(tmp_path):
    client = TestClient(create_app(SessionManager(tmp_path)))
    prompt = (
        "Launch to a 400 km orbit with 4 small asteroids moving at 0.5 km/s. Seed 12."
    )
    spec = client.post("/api/parse", json=dict(prompt=prompt, offline=True)).json()[
        "params"
    ]
    assert spec["seed"] == 12 and spec["target_altitude_km"] == 400
    assert spec["hazards"]["asteroids"] == [dict(count=4, size="small", speed_mps=500)]
    result = client.post("/api/preview", json=dict(spec=spec)).json()
    scan = result["screening"]
    assert scan["screened"] == scan["generated"] == 4
    assert scan == client.post("/api/preview", json=dict(spec=spec)).json()["screening"]
    for row in scan["closest"]:
        assert row["clearance_m"] == pytest.approx(
            row["distance_m"] - row["combined_radius_m"]
        )
        assert 0 <= row["tca_s"] <= result["feasibility"]["reference_s"]
        assert row["impact"] == (row["clearance_m"] <= 0)
    for bad in [
        dict(seed=True),
        dict(episodes=4.5),
        dict(unknown=True),
        dict(hazards=dict(asteroids=[dict(count=True)])),
        dict(hazard_timeline=[dict(type="wind", start_s=True, end_s=3)]),
    ]:
        assert client.post("/api/preview", json=dict(spec=bad)).status_code == 422


def test_model_cannot_rewrite_explicit_quantities(monkeypatch):
    raw = dict(
        mission_type="launch",
        target="orbit",
        target_altitude_km=200,
        fuel_pct=40,
        payload_kg=500,
        episodes=60,
        hazards={"asteroids": [{"count": 2}]},
    )
    monkeypatch.setattr(llm, "_call_commandcode", lambda _: (json.dumps(raw), "test"))
    result = llm.parse_prompt(
        "Launch into a 450 km orbit with 90% fuel, 75 kg payload, no asteroids. 8 attempts, seed 5."
    )
    spec = result["params"]
    assert result["provider"] == "commandcode:test"
    assert (
        spec["target_altitude_km"],
        spec["fuel_pct"],
        spec["payload_kg"],
        spec["episodes"],
        spec["seed"],
    ) == (450, 90, 75, 8, 5)
    assert spec["hazards"]["asteroids"] == []
    raw["episodes"] = True
    assert llm.parse_prompt("Launch into orbit")["provider"] == "offline-fallback"
    assert not llm.parse_prompt(
        "Launch without debris or rocks, no asteroids", offline=True
    )["params"]["hazards"]["debris"]


def test_fixed_policy_comparison_preserves_training_layout():
    from spaceforge_mvp.mission.scene import build_scene
    from spaceforge_mvp.mission.params import MissionSpec, AsteroidField, HazardsConfig
    from spaceforge_mvp.mission.policies import (
        FlightPolicy,
        run_policy_episode,
        policy_space_for_scene,
    )
    from spaceforge_mvp.mission.provenance import digest
    from spaceforge_mvp.mission.verification import compare_obstacles

    scene = build_scene(
        MissionSpec(
            time_limit_s=15, hazards=HazardsConfig(asteroids=[AsteroidField(count=2)])
        )
    )
    policy = FlightPolicy(scene, policy_space_for_scene(scene).initial_mean())
    replay = run_policy_episode(scene, policy, seed=1)
    original = digest(scene.spec.to_dict())
    study = compare_obstacles(scene, policy, replay, lambda: False)
    training, control, alternate = study["rows"]
    assert training["layout_seed"] == 7 and alternate["layout_seed"] == 8
    assert len({r["layout_sha256"] for r in study["rows"]}) == 3
    assert control["status"] == "NOT APPLICABLE" and control["generated"] == 0
    assert study["policy_sha256"] == digest(policy.to_model())
    assert original == digest(scene.spec.to_dict())
    assert study == compare_obstacles(scene, policy, replay, lambda: False)
    with pytest.raises(InterruptedError):
        compare_obstacles(scene, policy, replay, lambda: True)
