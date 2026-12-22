import numpy as np
import pytest

from spaceforge_mvp.analysis.actuators import engine, magnetic_torque, rcs, wheel_rate
from spaceforge_mvp.analysis.config import KINDS, Config
from spaceforge_mvp.analysis.missions import simulate
from spaceforge_mvp.analysis.power_thermal import budget
from spaceforge_mvp.analysis.sensors import measure
from spaceforge_mvp.analysis.spacecraft import load_vehicle


def test_resources():
    v = load_vehicle("dry,110\nfuel,10", "csv")
    assert v == load_vehicle('{"dry":110,"fuel":10}')
    with pytest.raises(ValueError):
        load_vehicle('{"dry":-10}')
    assert rcs(1, 0.01, 1, 0.02) == 0 and rcs(1, 0.02, 1, 0.02) == 0.02
    assert engine(v, 0.1, 0.5)[0][1] > 0
    assert magnetic_torque([1, 0, 0], [0, 1, 0])[2] == 1
    assert wheel_rate(v, np.ones(3) * 0.5, -np.ones(3), 1)[0] == 0
    assert budget(v, 290, False, 1.5e11, 1)[0] < 0 < budget(v, 290, True, 1.5e11, 1)[0]
    obs = measure(
        np.ones(19), np.ones(3) * 2, np.zeros(3), np.random.default_rng(1), v, "star"
    )
    assert obs["star"] is None and len(obs["gnss"]) == 6


def test_profiles_and_events():
    for name in KINDS:
        sim = simulate(Config(mission=name, duration=4))
        assert len(sim["history"]) <= 362 and sim["stats"]["accepted"]
    dock = simulate(Config(mission="dock", duration=70))
    assert dock["summary"]["success"] and dock["events"][-1]["name"] == "capture"
    land = simulate(
        Config(mission="descent", altitude_km=1, preset="lander", duration=120)
    )
    assert (
        land["summary"]["success"] and abs(land["summary"]["final_altitude_m"]) < 1e-4
    )
    assert not simulate(Config(mission="conjunction", miss_m=10))["summary"]["success"]
    sim = simulate(
        Config(
            mission="finite",
            duration=30,
            burn_s=20,
            stage_s=5,
            drop_kg=10,
            vehicle={"fuel": 1},
        )
    )
    assert sim["history"][-1]["mass_kg"] == pytest.approx(90)
    assert {"separation", "depletion"} <= {e["name"] for e in sim["events"]}
    assert not sim["summary"]["success"]
    tilted = simulate(
        Config(
            mission="finite",
            body_engine=True,
            duration=1,
            vehicle={"engine_position": (0, 0.1, 0)},
        )
    )
    assert tilted["history"][-1]["omega"][2] < 0
    assert (
        simulate(Config(mission="sil", duration=15, initial_rate=0.01))["history"][-1][
            "omega"
        ][2]
        < 0.01
    )


def test_pulsed_and_magnetic():
    a = simulate(Config(duration=1, rcs_duty=0.5, dipole_am2=1.0))
    assert a["summary"]["fuel_used_kg"] == pytest.approx(0.05 / (220 * 9.80665))
    assert a["history"][-1]["omega"][2] < 0
    b = simulate(
        Config(
            mission="descent",
            duration=25,
            altitude_km=1,
            altitude_event_km=0.75,
            preset="lander",
        )
    )
    assert "altitude descending" in [e["name"] for e in b["events"]]
