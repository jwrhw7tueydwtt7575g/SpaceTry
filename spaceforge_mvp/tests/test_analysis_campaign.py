from dataclasses import replace

import pytest

from spaceforge_mvp.analysis.config import Config
from spaceforge_mvp.analysis.jobs import Jobs
from spaceforge_mvp.analysis.missions import Cancelled
from spaceforge_mvp.analysis.montecarlo import campaign, interval


def test_sampling():
    c = Config(
        samples=6,
        duration=30,
        dispersions={"position_m": 10.0, "speed_mps": 1.0},
        sensor_fault=0.5,
    )
    a = campaign(c)
    assert campaign(c) == a and campaign(replace(c, seed=77)) != a
    m = a["monte_carlo"]
    assert m["wilson95"][0] <= m["probability"] <= m["wilson95"][1]
    assert len(m["altitude_envelope"]["p05"]) == 51
    assert interval(0, 10)[1] == pytest.approx(0.27753, abs=0.0001)
    assert set(a["sensitivity"]) == set(c.dispersions)
    with pytest.raises(Cancelled):
        campaign(c, lambda: True)


def test_cancel_and_isolation(tmp_path):
    jobs = Jobs(tmp_path)
    c = Config(duration=4000, adcs=True)
    key = jobs.submit("a", c)
    with pytest.raises(KeyError):
        jobs.get(key, "b")
    with pytest.raises(KeyError):
        jobs.get("../", "a")
    jobs.get(key, "a", True)
    jobs.pool.shutdown()
    assert jobs.get(key, "a")[1]["status"] == "cancelled"


def test_retention_preserves_unrelated_folders(tmp_path):
    import os

    from spaceforge_mvp.analysis.jobs import write

    a = tmp_path / ("a" * 32)
    b = tmp_path / ("b" * 32)
    a.mkdir()
    b.mkdir()
    write(a / "status.json", dict(id=a.name, owner="guest"))
    for path in (a, b):
        os.utime(path, (1, 1))
    Jobs(tmp_path).cleanup()
    assert b.exists() and not a.exists()


def test_stratified_campaign():
    c = Config(distribution="lhs", samples=8, duration=10, dispersions={"speed_mps": 1.0})
    mc = campaign(c)["monte_carlo"]
    assert mc["wilson95"] is None
    assert sorted(int((1+t["offset"]["speed_mps"])*4) for t in mc["trials"]) == list(range(8))
    assert mc == campaign(c)["monte_carlo"]


def test_dop853_mission_and_dense_event():
    pytest.importorskip("scipy")
    import numpy as np
    from spaceforge_mvp.analysis.integrator import HighOrderSolver
    solver = HighOrderSolver(1e-10, 1.0, 1e-12)
    step = solver.advance(lambda t,y: np.ones_like(y), 0, np.zeros(1), 1)
    assert step.root(lambda t,y: y[0] - .375) == pytest.approx(.375)
    c = Config(solver="dop853", duration=300, step=20)
    run = campaign(c)
    assert run["stats"]["dense_output"] == "dop853_order7"
    assert run["summary"]["final_altitude_m"] == pytest.approx(
        campaign(replace(c, solver="adaptive"))["summary"]["final_altitude_m"], abs=.05)
