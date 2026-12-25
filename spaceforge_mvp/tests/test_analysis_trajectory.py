import pytest
from fastapi.testclient import TestClient

from spaceforge_mvp.analysis.config import Config
from spaceforge_mvp.analysis.hil import (
    ADAPTERS,
    CcsdsAttitudeAdapter,
    FaultChannel,
    LinkProfile,
    get_adapter,
    parse_request as parse_hil_request,
    replay_loopback,
    run_loopback,
)
from spaceforge_mvp.analysis.trajectory import (
    optimize_finite_burn,
    parse_apoapsis_request,
    parse_request as parse_trajectory_request,
    target_apoapsis_burn,
)
from spaceforge_mvp.mission.sessions import SessionManager
from spaceforge_mvp.web.server import create_app


def test_finite_burn_optimizer_two_body_convergence_and_limits():
    cfg = Config(
        mission="finite",
        duration=80.0,
        step=0.5,
        tolerance=1e-10,
        burn_s=10.0,
        delta_v=50.0,
        vehicle={"fuel": 25.0},
    )
    a = optimize_finite_burn(cfg, target_delta_v_mps=50.0, tolerance_mps=0.1, max_iterations=20)
    b = optimize_finite_burn(cfg, target_delta_v_mps=50.0, tolerance_mps=0.1, max_iterations=20)
    assert a == b
    assert a["notice"].startswith("Decision support only.")
    assert a["converged"] is True
    assert abs(a["equivalent_delta_v_mps"] - 50.0) <= 0.1
    assert abs(a["delta_v_error_mps"]) <= 0.1
    assert 0.0 < a["burn_duration_s"] < 80.0
    assert a["fuel_used_kg"] > 0.0
    assert a["assumptions"]
    assert a["initial_radius_m"] > 0.0
    assert "violations" in a and not a["violations"]
    assert a["evaluations"] <= 22

    # Zero target returns a no-burn solution.
    zero = optimize_finite_burn(cfg, target_delta_v_mps=0.0)
    assert zero["burn_duration_s"] == 0.0 and zero["fuel_used_kg"] == 0.0

    # Unreachable target or invalid config is rejected clearly.
    with pytest.raises(ValueError):
        optimize_finite_burn(cfg, target_delta_v_mps=2500.0, tolerance_mps=0.1, max_iterations=6)
    with pytest.raises(ValueError):
        optimize_finite_burn(Config(mission="orbit", duration=60.0))
    with pytest.raises(ValueError):
        optimize_finite_burn(
            Config(mission="finite", duration=60.0, degree=2, vehicle={"fuel": 25.0})
        )
    with pytest.raises(ValueError):
        optimize_finite_burn(
            Config(mission="finite", duration=60.0, vehicle={"fuel": 25.0}),
            target_delta_v_mps=float("nan"),
        )
    with pytest.raises(ValueError):
        optimize_finite_burn(
            Config(mission="finite", duration=60.0, vehicle={"fuel": 25.0}),
            max_iterations=2,
        )
    with pytest.raises(ValueError):
        parse_trajectory_request({"config": cfg.__dict__, "extra": 1})
    assert parse_trajectory_request({"config": cfg.__dict__})["config"].mission == "finite"


def test_trajectory_api(tmp_path, monkeypatch):
    cfg = Config(
        mission="finite",
        duration=80.0,
        step=0.5,
        tolerance=1e-10,
        burn_s=10.0,
        delta_v=50.0,
        vehicle={"fuel": 25.0},
    )
    monkeypatch.setenv("ANALYSIS_DIR", str(tmp_path / "analysis"))
    api = TestClient(
        create_app(SessionManager(tmp_path / "sessions")),
        base_url="http://testserver/api/analysis/",
    )
    info = api.get("trajectory").json()
    assert info["route"] == "/api/analysis/trajectory/finite-burn"
    res = api.post(
        "trajectory/finite-burn",
        json={
            "config": cfg.__dict__,
            "target_delta_v_mps": 50.0,
            "tolerance_mps": 0.2,
            "max_iterations": 12,
        },
    )
    assert res.status_code == 200, res.text
    assert res.json()["converged"] is True
    assert api.post(
        "trajectory/finite-burn",
        json={"config": cfg.__dict__, "target_delta_v_mps": 5000.0},
    ).status_code == 422
    assert api.post(
        "trajectory/finite-burn",
        json={"config": cfg.__dict__, "bad": 1},
    ).status_code == 422


def test_adapter_roundtrip_and_registry():
    adapter = CcsdsAttitudeAdapter()
    raw = adapter.encode_command(7, 1.5, [0.1, -0.2, 0.3])
    assert adapter.decode_command(raw) == {
        "sequence": 7,
        "t_s": 1.5,
        "torque": [0.1, -0.2, 0.3],
    }
    tm = adapter.encode_telemetry(
        3, 1.5, [1.0, 0.0, 0.0, 0.0], [0.0, 0.0, 0.1], False
    )
    decoded = adapter.decode_telemetry(tm)
    assert decoded["sequence"] == 3 and decoded["time_s"] == pytest.approx(1.5)
    assert decoded["quaternion"] == [1.0, 0.0, 0.0, 0.0]
    assert decoded["watchdog"] is False
    ref = adapter.reference_command(1, dict(time_s=0.0, quaternion=[1, 0, 0, 0], omega=[0, 0, 0.02]))
    assert adapter.decode_command(ref)["sequence"] == 1
    with pytest.raises(ValueError):
        adapter.encode_command(1, 0.0, [2.0, 0, 0])
    with pytest.raises(ValueError):
        adapter.decode_command(b"bad")
    with pytest.raises(ValueError):
        get_adapter("unknown")
    assert "ccsds_attitude" in ADAPTERS


def test_loopback_nominal_and_fault_injection():
    nominal = run_loopback(LinkProfile(cycles=20, seed=3))
    repeat = run_loopback(LinkProfile(cycles=20, seed=3))
    assert nominal == repeat
    assert nominal["adapter"] == "ccsds_attitude"
    assert nominal["verdict"] == "PASS"
    assert nominal["accepted_commands"] == 20
    assert nominal["watchdog_cycles"] == 0
    assert nominal["link"]["injected"] == 20
    assert nominal["timing"]["max_command_latency_s"] == pytest.approx(0.0)
    assert nominal["notice"].startswith("Decision support only.")
    assert len(nominal["packets"]) == 20
    assert replay_loopback(nominal)["verified"] is True
    assert replay_loopback(nominal)["cycles"] == 20

    loss = run_loopback(LinkProfile(cycles=20, seed=4, loss=1.0))
    assert loss["verdict"] == "FAIL"
    assert loss["link"]["lost"] == 20
    assert loss["accepted_commands"] == 0
    assert loss["watchdog_cycles"] > 0
    assert replay_loopback(loss)["watchdog_cycles"] == loss["watchdog_cycles"]

    # Tampered replay record must fail verification.
    tampered = {**nominal, "packets": [dict(nominal["packets"][0], watchdog=True), *nominal["packets"][1:]]}
    with pytest.raises(ValueError):
        replay_loopback(tampered)
    corrupt_tm = {**nominal, "packets": [dict(nominal["packets"][0], tm="00" * 10), *nominal["packets"][1:]]}
    with pytest.raises(ValueError):
        replay_loopback(corrupt_tm)

    duplicate = run_loopback(LinkProfile(cycles=20, seed=4, duplicate=1.0))
    assert duplicate["verdict"] == "PASS"
    assert duplicate["link"]["duplicated"] == 20
    assert duplicate["link"]["suppressed"] > 0
    assert duplicate["accepted_commands"] == 20

    corrupted = run_loopback(LinkProfile(cycles=10, seed=4, corrupt=1.0))
    assert corrupted["verdict"] == "FAIL"
    assert corrupted["link"]["corrupted"] == 10
    assert corrupted["errors"] > 0

    delayed = run_loopback(LinkProfile(cycles=15, seed=4, delay_s=1.0, timeout=0.5))
    assert delayed["verdict"] == "FAIL"
    assert delayed["errors"] > 0 or delayed["watchdog_cycles"] > 0
    assert delayed["timing"]["max_command_latency_s"] == pytest.approx(1.0, abs=0.01)

    jitter = run_loopback(LinkProfile(cycles=20, seed=4, jitter_s=0.02))
    assert jitter["timing"]["max_command_latency_s"] <= 0.02 + 1e-9

    # Deterministic direct channel fault injection.
    ch = FaultChannel(LinkProfile(seed=5, loss=1.0))
    assert ch.inject(b"x", 0.0) == ([], dict(lost=1, duplicated=0, corrupted=0))
    for bad in (
        dict(cycles=0),
        dict(dt=0.0001),
        dict(timeout=0.01, dt=0.1),
        dict(loss=1.1),
        dict(delay_s=-1.0),
        dict(adapter="missing"),
    ):
        with pytest.raises(ValueError):
            LinkProfile(**bad)
    with pytest.raises(ValueError):
        parse_hil_request({"profile": {}} | {"extra": 1})
    with pytest.raises(ValueError):
        run_loopback(profile={"unknown": 1})


def test_full_force_fixture_assembly_tool(tmp_path, monkeypatch):
    import hashlib
    import json
    import subprocess
    import sys

    from spaceforge_mvp.analysis.config import Config
    from spaceforge_mvp.analysis.missions import simulate
    from spaceforge_mvp.analysis.validation.full_force import (
        _SampledEphemeris,
        assemble_fixture,
        plan,
        verify_fixture,
    )

    cfg = Config(
        mission="orbit",
        duration=60.0,
        altitude_km=20000.0,
        degree=2,
        srp=True,
        third_body=True,
        tolerance=1e-10,
        epoch="2025-01-01T00:00:00Z",
    )
    planned = plan(cfg)
    provider = _SampledEphemeris(cfg.epoch, planned["ephemeris_knots"])
    last = simulate(cfg, provider=provider)["history"][-1]
    result = dict(
        name="meo_combined",
        tool="TestReferenceTool",
        tool_version="1.0",
        source="synthetic assembly test only",
        command="pytest test_full_force_fixture_assembly_tool",
        generated_at="2026-12-23T00:00:00Z",
        gravity="zonal degree 2",
        ephemeris="fixture knots",
        integrator="test",
        final_state=last["r"] + last["v"],
        tolerance=dict(position_m=5.0, velocity_mps=0.005),
    )
    fixture = assemble_fixture(planned, result)
    raw = json.dumps(fixture, indent=2, sort_keys=True).encode()
    rows = verify_fixture(raw, hashlib.sha256(raw).hexdigest())
    assert any(r["status"] == "PASS" for r in rows)
    assert not any(r["status"] == "FAIL" for r in rows)

    for bad_result in (
        {**result, "tool": "SpaceForge"},
        {**result, "final_state": [1, 2, 3]},
        {**result, "extra": 1},
        {k: v for k, v in result.items() if k != "final_state"},
        {**result, "tolerance": {"position_m": 1000.0, "velocity_mps": 0.01}},
    ):
        with pytest.raises(ValueError):
            assemble_fixture(planned, bad_result)
    tampered = json.loads(json.dumps(planned))
    tampered["initial_state"][0] += 1.0
    with pytest.raises(ValueError):
        assemble_fixture(tampered, result)

    plan_file = tmp_path / "plan.json"
    result_file = tmp_path / "result.json"
    out_file = tmp_path / "fixture.json"
    plan_file.write_text(json.dumps(planned))
    result_file.write_text(json.dumps(result))
    completed = subprocess.run(
        [
            sys.executable,
            "examples/assemble_full_force_fixture.py",
            str(plan_file),
            str(result_file),
            "--out",
            str(out_file),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    summary = json.loads(completed.stdout)
    assert out_file.is_file()
    assert summary["sha256"] == hashlib.sha256(out_file.read_bytes()).hexdigest()
    assert "not" in summary["notice"].lower() or "review" in summary["notice"].lower()
    assert subprocess.run(
        [
            sys.executable,
            "examples/assemble_full_force_fixture.py",
            str(plan_file),
            str(result_file),
            "--out",
            str(out_file),
        ],
        capture_output=True,
    ).returncode != 0


def test_full_force_multi_case_and_sample_epochs(tmp_path):
    import hashlib
    import json
    import subprocess
    import sys

    from spaceforge_mvp.analysis.config import Config
    from spaceforge_mvp.analysis.missions import simulate
    from spaceforge_mvp.analysis.validation.full_force import (
        _SampledEphemeris,
        _propagate_sample_states,
        assemble_multi_fixture,
        plan,
        verify_fixture,
    )

    def build_pair(name, alt_km, duration):
        cfg = Config(
            mission="orbit",
            duration=duration,
            altitude_km=alt_km,
            degree=2,
            srp=True,
            third_body=True,
            tolerance=1e-10,
            epoch="2025-01-01T00:00:00Z",
        )
        planned = plan(cfg)
        provider = _SampledEphemeris(cfg.epoch, planned["ephemeris_knots"])
        epochs = [duration / 2.0, duration]
        sampled = _propagate_sample_states(cfg, provider, epochs)
        last = simulate(cfg, provider=provider)["history"][-1]
        result = dict(
            name=name,
            tool="TestReferenceTool",
            tool_version="1.0",
            source="synthetic multi-case test only",
            command="pytest test_full_force_multi_case_and_sample_epochs",
            generated_at="2026-12-25T00:00:00Z",
            gravity="zonal degree 2",
            ephemeris="fixture knots",
            integrator="test",
            final_state=last["r"] + last["v"],
            sample_states=[
                dict(t_s=t_s, state=st.tolist()) for t_s, st in zip(epochs, sampled)
            ],
            tolerance=dict(position_m=5.0, velocity_mps=0.005),
        )
        return planned, result

    p1, r1 = build_pair("leo_case", 400.0, 60.0)
    p2, r2 = build_pair("meo_case", 20000.0, 120.0)
    fixture = assemble_multi_fixture([(p1, r1), (p2, r2)])
    raw = json.dumps(fixture, indent=2, sort_keys=True).encode()
    rows = verify_fixture(raw, hashlib.sha256(raw).hexdigest())
    assert any("max epoch position" in r["name"] for r in rows)
    assert all(r["status"] == "PASS" for r in rows)

    # Mid-arc corruption must fail even when final_state matches exactly.
    bad_mid = json.loads(json.dumps(fixture))
    bad_mid["cases"][0]["sample_states"][0]["state"][0] += 50.0
    bad_raw = json.dumps(bad_mid, sort_keys=True).encode()
    bad_rows = verify_fixture(bad_raw, hashlib.sha256(bad_raw).hexdigest())
    assert any(r["status"] == "FAIL" and "max epoch position" in r["name"] for r in bad_rows)

    # Invalid sample_states and duplicate names rejected.
    with pytest.raises(ValueError):
        assemble_multi_fixture([(p1, r1), (p1, r1)])
    with pytest.raises(ValueError):
        assemble_multi_fixture(
            [(p1, {**r1, "sample_states": [{"t_s": 0.0, "state": r1["final_state"]}]})]
        )
    with pytest.raises(ValueError):
        assemble_multi_fixture(
            [
                (
                    p1,
                    {
                        **r1,
                        "sample_states": [
                            {"t_s": 40.0, "state": r1["final_state"]},
                            {"t_s": 20.0, "state": r1["final_state"]},
                        ],
                    },
                )
            ]
        )
    with pytest.raises(ValueError):
        assemble_multi_fixture([(p1, r1), (p2, {**r2, "tool": "OtherTool"})])

    # CLI --multi assembly works cleanly
    p1f, r1f = tmp_path / "p1.json", tmp_path / "r1.json"
    p2f, r2f = tmp_path / "p2.json", tmp_path / "r2.json"
    manifest = tmp_path / "manifest.json"
    out_file = tmp_path / "multi.json"
    for path, obj in (
        (p1f, p1),
        (r1f, r1),
        (p2f, p2),
        (r2f, r2),
        (
            manifest,
            [
                {"plan": "p1.json", "result": "r1.json"},
                {"plan": "p2.json", "result": "r2.json"},
            ],
        ),
    ):
        path.write_text(json.dumps(obj))
    completed = subprocess.run(
        [
            sys.executable,
            "examples/assemble_full_force_fixture.py",
            "--multi",
            str(manifest),
            "--out",
            str(out_file),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    summary = json.loads(completed.stdout)
    assert summary["sha256"] == hashlib.sha256(out_file.read_bytes()).hexdigest()

    # External operator templates must fail explicitly without silent fallback
    for script in (
        "examples/external_vv/run_orekit_plan.py",
        "examples/external_vv/run_basilisk_plan.py",
    ):
        proc = subprocess.run(
            [
                sys.executable,
                script,
                str(p1f),
                "--name",
                "leo_case",
                "--out",
                str(tmp_path / "unused.json"),
            ],
            capture_output=True,
            text=True,
        )
        assert proc.returncode != 0
        assert not (tmp_path / "unused.json").exists()


def test_hil_api(tmp_path, monkeypatch):
    monkeypatch.setenv("ANALYSIS_DIR", str(tmp_path / "analysis"))
    api = TestClient(
        create_app(SessionManager(tmp_path / "sessions")),
        base_url="http://testserver/api/analysis/",
    )
    info = api.get("hil").json()
    assert info["route"] == "/api/analysis/hil/run"
    assert "ccsds_attitude" in info["adapters"]
    res = api.post("hil/run", json={"cycles": 8, "seed": 2})
    assert res.status_code == 200, res.text
    assert res.json()["verdict"] == "PASS"
    res2 = api.post("hil/run", json={"profile": {"cycles": 8, "loss": 1.0}})
    assert res2.status_code == 200 and res2.json()["verdict"] == "FAIL"
    assert api.post("hil/run", json={"cycles": 999}).status_code == 422
    assert api.post("hil/run", json={"unknown": 1}).status_code == 422


def test_finite_burn_apoapsis_targeting_and_api(tmp_path, monkeypatch):
    cfg = Config(
        mission="finite",
        altitude_km=400.0,
        duration=180.0,
        step=0.5,
        tolerance=1e-10,
        burn_s=10.0,
        vehicle={"fuel": 25.0},
    )
    res = target_apoapsis_burn(cfg, target_apoapsis_km=600.0, tolerance_km=0.5, max_iterations=24)
    assert res["converged"] is True
    assert res["notice"].startswith("Decision support only.")
    assert abs(res["apoapsis_km"] - 600.0) <= 0.5
    assert res["eccentricity"] > 0.0 and res["eccentricity"] < 1.0
    assert res["hohmann_dv1_reference_mps"] > 0.0
    # Finite burn uses at least roughly the ideal impulsive Hohmann dv1.
    assert abs(res["rocket_equation_delta_v_mps"] - res["hohmann_dv1_reference_mps"]) < 10.0
    assert res["limits"]["two_body_point_mass"] is True
    assert res["limits"]["requires_positive_thrust_and_fuel"] is True

    # Zero-thrust and zero-fuel spacecraft are explicitly rejected.
    with pytest.raises(ValueError):
        target_apoapsis_burn(
            Config(mission="finite", duration=120.0, vehicle={"thrust": 0.0, "fuel": 25.0}),
            target_apoapsis_km=600.0,
        )
    with pytest.raises(ValueError):
        target_apoapsis_burn(
            Config(mission="finite", duration=120.0, vehicle={"fuel": 0.0}),
            target_apoapsis_km=600.0,
        )
    with pytest.raises(ValueError):
        target_apoapsis_burn(cfg, target_apoapsis_km=350.0)  # below initial altitude
    with pytest.raises(ValueError):
        target_apoapsis_burn(cfg, target_apoapsis_km=50000.0, max_iterations=8)  # unreachable
    with pytest.raises(ValueError):
        parse_apoapsis_request({"config": cfg.__dict__})

    monkeypatch.setenv("ANALYSIS_DIR", str(tmp_path / "analysis"))
    api = TestClient(
        create_app(SessionManager(tmp_path / "sessions")),
        base_url="http://testserver/api/analysis/",
    )
    assert api.get("trajectory").json()["apoapsis_route"] == "/api/analysis/trajectory/apoapsis"
    r = api.post(
        "trajectory/apoapsis",
        json={"config": cfg.__dict__, "target_apoapsis_km": 600.0, "tolerance_km": 1.0},
    )
    assert r.status_code == 200, r.text
    assert abs(r.json()["apoapsis_km"] - 600.0) <= 1.0
    assert api.post("trajectory/apoapsis", json={"config": cfg.__dict__, "target_apoapsis_km": 300.0}).status_code == 422
