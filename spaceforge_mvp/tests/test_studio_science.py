import pytest
from fastapi.testclient import TestClient
from spaceforge_mvp.mission.params import MissionSpec, validate_spec
from spaceforge_mvp.mission.provenance import flight_hash, SCHEMA
from spaceforge_mvp.mission.verification import benchmarks
from spaceforge_mvp.mission.scene import build_scene
from spaceforge_mvp.mission.sessions import SessionManager
from spaceforge_mvp.web.server import create_app


def test_planar_reference_bounds():
    b = benchmarks()
    assert b["passed"], [row for row in b["checks"] if not row["passed"]]
    assert b["max_drift"] < 1e-8
    for profile in ("design", "rs25"):
        scene = build_scene(
            validate_spec(
                MissionSpec(engine_profile=profile, fuel_pct=10, time_limit_s=15)
            )
        )
        assert scene.analysis["verification"]["passed"]
        f = scene.analysis["feasibility"]
        assert f["margin_mps"] < 0 and f["warnings"] and not f["reference_success"]
        assert f["reference_s"] <= 15.01


def test_schema_cosmetics_and_metadata():
    spec = validate_spec(MissionSpec.from_dict({"seed": 30}))
    assert spec.schema_version == SCHEMA
    assert set(spec.provenance) == set(spec.to_dict()) - {"provenance"}
    assert (
        spec.to_dict() == validate_spec(MissionSpec.from_dict(spec.to_dict())).to_dict()
    )
    original = flight_hash(spec)
    spec.rocket_livery = {"accent": "#224488"}
    assert original == flight_hash(spec)
    spec.fuel_pct = 50
    assert original != flight_hash(spec)
    with pytest.raises(ValueError):
        validate_spec(MissionSpec.from_dict({"schema_version": 999}))


def test_locked_reparse_and_round_trip(tmp_path):
    client = TestClient(create_app(SessionManager(tmp_path)))
    before = client.post(
        "/api/parse",
        json={
            "offline": True,
            "prompt": "Fly to a 400 km orbit with eccentricity 0.05",
        },
    ).json()["params"]
    assert before["target_eccentricity"] == 0.05
    after = client.post(
        "/api/parse",
        json={
            "offline": True,
            "prompt": "Fly to a 200 km orbit",
            "previous": before,
            "locked": ["target_altitude_km"],
        },
    ).json()["params"]
    assert after["target_altitude_km"] == 400
    assert after["provenance"]["target_altitude_km"]["source"] == "User-locked"
    result = client.post("/api/preview", json={"spec": after}).json()
    assert result["spec"]["provenance"] == after["provenance"]
    assert result["verification"]["passed"]
    assert result == client.post("/api/preview", json={"spec": after}).json()

@pytest.mark.parametrize(("target","days"),[("moon",4.98),("mars",258.9)])
def test_patched_arrival_speed_energy_and_time(target,days):
    import math
    from spaceforge_mvp.mission.physics import MissionSim
    spec=validate_spec(MissionSpec(goal_type="orbit_insertion",target=target,arrival_profile="earth_transfer"))
    scene=build_scene(spec)
    f=scene.analysis["feasibility"]
    transfer=f["transfer"]
    sim=MissionSim(spec,scene.body)
    v=math.hypot(*sim.vel)
    assert abs(transfer["coast_days"]-days)<.2
    assert v==pytest.approx(transfer["arrival_mps"])
    assert v*v-2*scene.body.mu_m3_s2/math.hypot(*sim.pos)==pytest.approx(transfer["excess_mps"]**2)
    assert 2500<transfer["departure_mps"]<4200

def test_solar_pressure_drag_attitude_and_leak():
    import numpy as np
    from spaceforge_mvp.mission.bodies import BODIES
    from spaceforge_mvp.mission.physics import MissionSim
    body=BODIES["earth"]
    s=MissionSim(validate_spec(MissionSpec()),body)
    s._update_time_hazards()
    s._attitude_step(.1,3.)
    assert abs(s.omega)<=1.9 and abs(s.torque_nm/s.inertia)<=4.5001
    x=np.array([0.,body.radius_m])
    v=np.array([100.,0.])
    a=s._accel(x,v,s.mass_kg,0,0,0)
    assert a[0]==pytest.approx(-.5*1.225*s.rocket.drag_area_m2*10000/s.mass_kg)
    assert a[1]==pytest.approx(-body.gravity)
    x[1]+=400000
    s.spec.solar_pressure=True
    a=s._accel(x,v,s.mass_kg,0,0,0)
    assert 0<a[0]<1e-8
    s.leaking=True
    s.leak_rate_kg_s=3
    mass=s.mass_kg
    s._burn_fuel(0,2)
    assert s.mass_kg==pytest.approx(mass-6)
