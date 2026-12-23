import math

import numpy as np
import pytest

from spaceforge_mvp.analysis import forces as a
from spaceforge_mvp.analysis import frames as f
from spaceforge_mvp.analysis.attitude import derivative
from spaceforge_mvp.analysis.constants import AU, BODIES_3D, C0
from spaceforge_mvp.analysis.integrator import Solver
from spaceforge_mvp.analysis.state import State
from spaceforge_mvp.mission.params import HazardsConfig

b = BODIES_3D["earth"]


def test_frames():
    rng = np.random.default_rng(11)
    for _ in range(40):
        q = f.unit(rng.normal(size=4))
        m = f.matrix(q)
        assert np.allclose(m.T @ m, np.eye(3))
        r, v = f.cartesian(b.mu, 7e6, *rng.uniform(0.01, 0.7, 4), rng.uniform(0, 6))
        assert np.allclose(f.cartesian(b.mu, *f.elements(b.mu, r, v)), (r, v))
        assert np.allclose(
            f.fixed(*f.fixed(r, v, 0.4, b.spin), 0.4, b.spin, True), (r, v)
        )
        axes = f.rtn(r, v)
        assert np.allclose(axes @ axes.T, np.eye(3))
        assert State(r, v, 40, 1).vector().size == 19
    assert f.time_scales("2025-01-01T00:00:00Z")["TAI"].endswith("37")
    # 2017–2100 uses the latest known offset provisionally; document and test
    # the explicit boundary rather than silently failing all post-2026 dates.
    assert f.utc("2035-01-01T00:00:00Z").year == 2035
    assert f.time_scales("2030-01-01T00:00:00Z")["TAI"].endswith("37")
    with pytest.raises(ValueError):
        f.utc("2101-01-01T00:00:00Z")
    for hazard in ("wind", "fuel_leak"):
        parsed = HazardsConfig.from_dict({hazard: "false"})
        assert getattr(parsed, hazard) is False
    with pytest.raises(ValueError):
        HazardsConfig.from_dict({"wind": "maybe"})


def test_gravity_and_files():
    data = (
        "radius 6378136.3\nearth_gravity_constant 3.986e14\nnorm fully_normalized\nend_of_head\n"
        + "".join(f"gfc {n} 0 {c} 0\n" for n, c in enumerate(C0, 2))
    )
    assert a.gfc(data) == b.zonals
    for bad in [
        data * 2,
        data.replace(str(C0[0]), "nan"),
        "",
        data.replace("gfc", "gfct"),
    ]:
        with pytest.raises(ValueError):
            a.gfc(bad)
    r = np.array([7e6, 0.0, 0.0])
    assert a.gravity(r, b, 2)[0][0] == pytest.approx(
        -b.mu / 7e6**2 * (1 + 1.5 * b.zonals[0] * (b.reference_radius / 7e6) ** 2)
    )
    assert np.isfinite(a.gravity(r, b, 6)[0]).all()
    for name, j2 in [("moon", 0.00020324), ("mars", 0.0019586)]:
        other = BODIES_3D[name]
        assert other.zonals[0] == pytest.approx(j2, rel=0.001)
        assert a.gravity(r, other, 6).source == name + "_zonals"
    with pytest.raises(ValueError):
        a.gravity(r, BODIES_3D["sun"], 2)
    assert a.magnetic(r, b)[2] < 0
    assert a.density("moon", 0) == 0
    assert a.density("mars", 11100) == pytest.approx(0.02 / math.e)
    assert a.air(r, np.zeros(3), b)[1] < 0
    assert a.drag(np.array([10.0, 0, 0]), 1.0, 0.02)[0][0] == -1
    sun = np.array([AU, 0.0, 0.0])
    assert not a.radiation(-r, sun, b.radius, 1)[0].any()
    assert a.radiation(r, sun, b.radius, 1)[0][0] == pytest.approx(-4.54e-6, rel=0.002)
    assert a.third(r, sun, BODIES_3D["sun"].mu)[0][0] > 0
    assert (
        len(
            a.total(a.perturbations("earth", 6, 1, 1, True, 0), 0, r, np.zeros(3), 1)[1]
        )
        == 5
    )
    # Mars third-body composition is Sun + Earth. The Earth's Moon must never
    # be selected as a Mars-centered perturber.
    mars = BODIES_3D["mars"]
    mr = np.array([mars.radius + 250000.0, 0.0, 0.0])
    ep = a.Analytic()
    expected = sum(
        (
            a.third(mr, ep.position(name, "mars", 0.0), BODIES_3D[name].mu)[0]
            for name in ("sun", "earth")
        ),
        np.zeros(3),
    )
    acc, _ = a.total(a.perturbations("mars", 0, 0, 0, True, 0), 0, mr, np.zeros(3), 1)
    assert np.allclose(acc - a.gravity(mr, mars)[0], expected, atol=1e-15)


def test_adaptive_orbit():
    r = 7e6
    v = math.sqrt(b.mu / r)
    period = math.tau * r / v
    y = np.array([r, 0, 0, 0, v, 0])
    start = y.copy()
    t = 0
    s = Solver(1e-10, 500)
    while t < period:
        seg = s.advance(lambda t, y: np.r_[y[3:], a.gravity(y[:3], b)[0]], t, y, period)
        y = seg.y1
        t = seg.end
        if seg.start < period / 4 <= t:
            assert abs(seg.root(lambda t, y: y[0]) - period / 4) < 0.001
    assert np.linalg.norm(y - start) < 0.02 and s.stats["rejected"] > 0
    qdot, wdot = derivative(
        [1, 0, 0, 0], np.zeros(3), np.zeros(3), np.eye(3) * 2, np.ones(3), np.zeros(3)
    )
    assert not qdot.any() and np.allclose(wdot, 0.5)
