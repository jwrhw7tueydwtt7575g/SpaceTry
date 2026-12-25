"""Unit and negative tests for Phase 3 estimation consistency, Pc, UQ, and geomagnetism."""

import math

import numpy as np
import pytest

from spaceforge_mvp.analysis.config import Config
from spaceforge_mvp.analysis.conjunction import (
    alfano_pc_2d,
    b_plane_projection,
    conjunction_risk,
)
from spaceforge_mvp.analysis.constants import BODIES_3D
from spaceforge_mvp.analysis.filter_consistency import (
    chi2_cdf,
    chi2_ppf,
    evaluate_consistency,
    run_attitude_mekf_consistency,
    run_orbit_ekf_consistency,
)
from spaceforge_mvp.analysis.forces import magnetic
from spaceforge_mvp.analysis.geomagnetic import (
    GeomagneticModel,
    magnetic_potential_and_field_ecef,
    parse_igrf_shc,
)
from spaceforge_mvp.analysis.uq import (
    latin_hypercube,
    sample_correlated_normal,
    sobol_indices,
    subset_simulation,
)


def test_conjunction_bplane_and_alfano_pc():
    # Exact isotropic closed form
    for sigma, hbr in ((100.0, 10.0), (20.0, 10.0), (5.0, 10.0)):
        exact = 1.0 - math.exp(-(hbr * hbr) / (2.0 * sigma * sigma))
        assert alfano_pc_2d(0.0, 0.0, sigma, sigma, hbr) == pytest.approx(
            exact, rel=1e-12
        )

    # Anisotropic Monte Carlo cross-check
    rng = np.random.default_rng(99)
    sx, sy, xm, ym, hbr = 20.0, 200.0, 35.0, 80.0, 15.0
    draws = rng.normal([xm, ym], [sx, sy], size=(100000, 2))
    mc = float(np.mean(draws[:, 0] ** 2 + draws[:, 1] ** 2 <= hbr**2))
    pc = alfano_pc_2d(xm, ym, sx, sy, hbr)
    assert abs(pc - mc) < 4.0 * math.sqrt(mc * (1.0 - mc) / 100000)

    # Dilution warning fires when uncertainty dwarfs miss distance
    res = conjunction_risk(
        [100.0, 0.0, 0.0],
        [0.0, 14000.0, 0.0],
        np.diag([500.0**2, 100.0**2, 200.0**2]),
        10.0,
    )
    assert res["pc_max"] >= res["pc"]
    assert res["dilution_warning"] is True
    assert "not flight certification" in res["notice"].lower()

    # Exact zero miss distance still constructs orthonormal B-plane
    proj = b_plane_projection([0.0, 0.0, 0.0], [0.0, 1000.0, 0.0], np.eye(3) * 100.0)
    assert proj["mahalanobis"] == 0.0

    # Negative tests: non-PD, asymmetric, zero velocity, bool
    for bad in (
        lambda: conjunction_risk([10, 0, 0], [0, 1000, 0], np.diag([10, -1, 10]), 5.0),
        lambda: conjunction_risk([10, 0, 0], [0, 1000, 0], [[10, 2, 0], [0, 10, 0], [0, 0, 10]], 5.0),
        lambda: conjunction_risk([10, 0, 0], [0, 0, 0], np.eye(3) * 10.0, 5.0),
        lambda: alfano_pc_2d(0.0, 0.0, 10.0, 10.0, True),  # type: ignore[arg-type]
    ):
        with pytest.raises(ValueError):
            bad()


def test_uq_correlated_lhs_sobol_subset():
    cov = np.array([[4.0, 1.8], [1.8, 1.0]])
    samples = sample_correlated_normal([1.0, -2.0], cov, 4000, seed=5)
    assert np.allclose(samples.mean(axis=0), [1.0, -2.0], atol=0.1)
    assert np.allclose(np.cov(samples, rowvar=False), cov, atol=0.25)

    lhs = latin_hypercube(50, 3, seed=3)
    assert lhs.shape == (50, 3) and np.all((lhs >= 0.0) & (lhs < 1.0))
    # Exactly one point per stratum per column
    for j in range(3):
        assert len(set(np.floor(lhs[:, j] * 50).astype(int))) == 50

    # Ishigami Sobol indices
    sob = sobol_indices(
        lambda x: math.sin(x[0]) + 7.0 * (math.sin(x[1]) ** 2) + 0.1 * (x[2] ** 4) * math.sin(x[0]),
        [(-math.pi, math.pi)] * 3,
        n_base=4096,
        seed=7,
    )
    for got, ref in zip(sob["first_order"], (0.313905, 0.442411, 0.0)):
        assert abs(got - ref) < 0.06
    for got, ref in zip(sob["total_order"], (0.557589, 0.442411, 0.243684)):
        assert abs(got - ref) < 0.06

    # Subset simulation vs analytic Gaussian tail P(Z1 >= 3.5)
    ss = subset_simulation(lambda u: float(u[0]), 2, 3.5, p0=0.1, n_level=600, max_levels=8, seed=11)
    exact_tail = 0.5 * math.erfc(3.5 / math.sqrt(2.0))
    assert ss["reached_threshold"] is True
    assert ss["probability"] is not None
    assert 0.3 * exact_tail < ss["probability"] < 3.0 * exact_tail

    with pytest.raises(ValueError):
        sample_correlated_normal([0, 0], [[1, 2], [2, 1]], 10)  # non-PD
    with pytest.raises(ValueError):
        sobol_indices(lambda x: 1.0, [(0.0, 1.0)], n_base=64)  # zero variance
    with pytest.raises(ValueError):
        latin_hypercube(True, 2)  # type: ignore[arg-type]


def test_filter_consistency_and_chi2():
    assert chi2_cdf(chi2_ppf(0.975, 6), 6) == pytest.approx(0.975, abs=1e-10)
    assert chi2_ppf(0.975, 6) == pytest.approx(14.44937533544792, abs=1e-5)
    assert chi2_ppf(0.025, 6) == pytest.approx(1.2373442457912028, abs=1e-5)

    assert evaluate_consistency([6.0] * 10, 6)["verdict"] == "consistent"
    assert evaluate_consistency([0.5] * 10, 6)["verdict"] == "conservative"
    assert evaluate_consistency([30.0] * 10, 6)["verdict"] == "overconfident"

    orbit_c = run_orbit_ekf_consistency(
        Config(mission="leo", duration=300.0, degree=0),
        seeds=(1, 2, 3, 4, 5),
        sample_count=20,
        pos_sigma_m=10.0,
        vel_sigma_mps=0.1,
        accel_sigma_mps2=1e-5,
    )
    assert orbit_c["summary"]["within_bounds"] is True
    assert orbit_c["summary"]["count"] == 100

    att_c = run_attitude_mekf_consistency(
        Config(mission="leo", duration=60.0, adcs=True, initial_rate=0.01),
        seeds=(1, 2, 3),
        sample_count=20,
    )
    assert att_c["summary"]["count"] == 60
    assert math.isfinite(att_c["summary"]["mean"])

    with pytest.raises(ValueError):
        run_orbit_ekf_consistency(Config(), seeds=(1,))
    with pytest.raises(ValueError):
        chi2_ppf(1.0, 6)


def test_geomagnetic_sh_and_shc_parser():
    # Match legacy forces.magnetic sign (+31200 nT at body radius)
    b = BODIES_3D["earth"]
    dip_legacy = GeomagneticModel.axial_dipole(+31200.0, reference_radius_m=b.radius)
    for pt in (
        np.array([7e6, 0.0, 0.0]),
        np.array([3e6, -4e6, 5e6]),
        np.array([0.0, 0.0, 7e6]),
    ):
        _, bg = magnetic_potential_and_field_ecef(pt, dip_legacy)
        assert np.allclose(bg, magnetic(pt, b), atol=1e-12, rtol=0.0)

    # Multi-epoch synthetic SHC parsing + linear secular interpolation
    shc = (
        "# Synthetic test SHC (NOT IGRF-14)\n"
        "1 2 2\n"
        "2020.0 2025.0\n"
        "1 0 -29400.0 -29350.0\n"
        "1 1 -1450.0 -1400.0\n"
        "1 -1 4650.0 4600.0\n"
        "2 0 -2500.0 -2520.0\n"
        "2 2 1680.0 1650.0\n"
        "2 -2 -300.0 -320.0\n"
    )
    gm = parse_igrf_shc(shc)
    assert gm.degree == 2 and gm.epochs == (2020.0, 2025.0)
    g_mid, _ = gm.coeffs_at(2022.5)
    assert g_mid[1, 0] == pytest.approx(-29375.0)
    with pytest.raises(ValueError):
        gm.coeffs_at(2030.0, strict=True)

    # Verify B = -grad(V) right at the North Pole (singularity-free) and generic point
    for pt in (np.array([4.1e6, -2.8e6, 5.1e6]), np.array([0.0, 0.0, 7e6])):
        _, b_sh = magnetic_potential_and_field_ecef(pt, gm, decimal_year=2022.5)
        fd = np.array(
            [
                -(
                    magnetic_potential_and_field_ecef(pt + np.eye(3)[k], gm, 2022.5)[0]
                    - magnetic_potential_and_field_ecef(pt - np.eye(3)[k], gm, 2022.5)[0]
                )
                / 2.0
                for k in range(3)
            ]
        )
        assert np.linalg.norm(b_sh - fd) / np.linalg.norm(fd) < 1e-8

    with pytest.raises(ValueError):
        parse_igrf_shc("1 20 1\n2025.0\n1 0 -29400.0\n")
