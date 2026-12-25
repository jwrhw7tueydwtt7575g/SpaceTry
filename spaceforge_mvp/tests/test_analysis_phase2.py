"""Unit and negative tests for Phase 2 astrodynamics & environment modules."""

import math

import numpy as np
import pytest

from spaceforge_mvp.analysis.aerodynamics import (
    molecular_speed_ratio,
    sentman_flat_plate,
)
from spaceforge_mvp.analysis.atmosphere import (
    DefaultAtmosphere,
    DynamicAdapterBridge,
    SpaceWeather,
)
from spaceforge_mvp.analysis.constants import BODIES_3D, C0
from spaceforge_mvp.analysis.earth_orientation import (
    EopRecord,
    EopTable,
    earth_rotation_angle,
    ecef_to_geodetic,
    geodetic_to_ecef,
    iau1976_precession_matrix,
    icrf_to_itrs,
    is_leap_provisional,
    itrs_to_icrf,
    polar_motion_matrix,
)
from spaceforge_mvp.analysis.forces import gravity
from spaceforge_mvp.analysis.gravity_field import (
    SphericalHarmonicField,
    parse_icgem_full,
    pines_gravity,
)


def test_earth_orientation_and_wgs84():
    assert earth_rotation_angle(2451545.0) == pytest.approx(
        math.radians(280.46061837504), abs=1e-12
    )
    assert is_leap_provisional("2025-01-01T00:00:00Z") is False
    assert is_leap_provisional("2027-01-01T00:00:00Z") is True
    assert is_leap_provisional("2016-12-31T00:00:00Z") is False

    prec = iau1976_precession_matrix(0.25)
    assert np.allclose(prec.T @ prec, np.eye(3), atol=1e-14)
    assert np.linalg.det(prec) == pytest.approx(1.0, abs=1e-14)
    pm = polar_motion_matrix(0.15, 0.35, 0.25)
    assert np.allclose(pm.T @ pm, np.eye(3), atol=1e-14)

    csv_text = (
        "mjd_utc,xp_arcsec,yp_arcsec,dut1_s,lod_s\n"
        "60675.0,0.10,0.30,-0.04,0.001\n"
        "60677.0,0.20,0.50,-0.06,0.002\n"
    )
    eop = EopTable.from_csv(csv_text, strict=True)
    mid = eop.at(60676.0)
    assert mid.xp_arcsec == pytest.approx(0.15)
    assert mid.dut1_s == pytest.approx(-0.05)
    with pytest.raises(ValueError):
        eop.at(60680.0)  # strict mode rejects extrapolation

    r_i = np.array([7e6, -1.2e6, 2.5e6])
    v_i = np.array([1000.0, 7100.0, -900.0])
    r_f, v_f = icrf_to_itrs(r_i, v_i, "2025-01-01T00:00:00Z", eop)
    r_b, v_b = itrs_to_icrf(r_f, v_f, "2025-01-01T00:00:00Z", eop)
    assert np.allclose(r_b, r_i, atol=1e-7)
    assert np.allclose(v_b, v_i, atol=1e-10)

    for lat, lon, h in (
        (0.0, 0.0, 0.0),
        (51.6, -0.1, 120.0),
        (-33.86, 151.2, 58.0),
        (90.0, 0.0, 500.0),
        (-89.99, 123.4, 2800.0),
    ):
        xyz = geodetic_to_ecef(lat, lon, h)
        lat2, lon2, h2 = ecef_to_geodetic(xyz)
        assert lat2 == pytest.approx(lat, abs=1e-9)
        if abs(lat) < 89.999:
            assert lon2 == pytest.approx(lon, abs=1e-9)
        assert h2 == pytest.approx(h, abs=1e-6)

    for bad in (
        lambda: EopRecord(True, 0.0, 0.0, 0.0),
        lambda: EopRecord(60000.0, 50.0, 0.0, 0.0),
        lambda: EopTable.from_csv("bad,header\n1,2\n"),
        lambda: earth_rotation_angle(math.nan),
        lambda: geodetic_to_ecef(95.0, 0.0, 0.0),
    ):
        with pytest.raises(ValueError):
            bad()


def test_pines_gravity_and_icgem_parser():
    b = BODIES_3D["earth"]
    zf = SphericalHarmonicField.from_zonals(b.mu, b.reference_radius, b.zonals)
    for pt in (
        np.array([7e6, 0.0, 0.0]),
        np.array([4e6, 3e6, 5e6]),
        np.array([0.0, 0.0, 7e6]),
        np.array([0.0, 0.0, -7e6]),
    ):
        _, acc = pines_gravity(pt, zf, degree=6)
        assert np.allclose(acc, gravity(pt, b, degree=6)[0], atol=1e-12, rtol=0.0)

    # ICGEM parser with tesseral/sectoral terms
    gfc = (
        f"radius {b.reference_radius}\n"
        f"earth_gravity_constant {b.mu}\n"
        "norm fully_normalized\n"
        "end_of_head\n"
        + "".join(f"gfc {n} 0 {c} 0.0\n" for n, c in enumerate(C0, 2))
        + "gfc 2 2 2.43938357e-6 -1.4002737e-6\n"
        + "gfc 3 1 2.03046201e-6 2.48200416e-7\n"
    )
    field = parse_icgem_full(gfc, max_degree=6)
    assert field.degree == 6
    for pt in (
        np.array([4.2e6, -3.1e6, 5.0e6]),
        np.array([0.0, 0.0, 7e6]),
        np.array([0.0, 0.0, -7e6]),
    ):
        _, acc = pines_gravity(pt, field)
        fd = np.array(
            [
                (
                    pines_gravity(pt + np.eye(3)[k], field)[0]
                    - pines_gravity(pt - np.eye(3)[k], field)[0]
                )
                / 2.0
                for k in range(3)
            ]
        )
        assert np.linalg.norm(acc - fd) / np.linalg.norm(fd) < 1e-8

    with pytest.raises(ValueError):
        pines_gravity([0.0, 0.0, 0.0], field)
    with pytest.raises(ValueError):
        parse_icgem_full(gfc.replace("gfc 2 2", "gfct 2 2"))
    with pytest.raises(ValueError):
        parse_icgem_full(gfc, max_degree=25)


def test_sentman_and_dynamic_atmosphere():
    s = molecular_speed_ratio(7600.0, 900.0)
    assert 7.0 < s < 9.0

    # Hyperthermal normal limit approaches 2.0
    normal = sentman_flat_plate(math.pi / 2.0, 1000.0, 300.0, 900.0)
    assert normal["cd"] == pytest.approx(2.0, abs=2e-3)
    assert abs(normal["cl"]) < 1e-12

    # Edge-on analytic two-sided skin friction
    edge = sentman_flat_plate(0.0, 8.0, 300.0, 900.0)
    assert edge["cn"] == 0.0
    assert edge["cl"] == 0.0
    assert edge["ct"] == pytest.approx(2.0 / (math.sqrt(math.pi) * 8.0), abs=1e-12)

    # Monotonic drag with angle of attack
    cds = [sentman_flat_plate(a, 8.0)["cd"] for a in (0.0, 0.3, 0.8, math.pi / 2.0)]
    assert cds == sorted(cds)

    # Negative inputs
    for kwargs in (
        dict(angle_of_attack_rad=-0.1, speed_ratio=8.0),
        dict(angle_of_attack_rad=2.0, speed_ratio=8.0),
        dict(angle_of_attack_rad=0.5, speed_ratio=0.0),
        dict(angle_of_attack_rad=0.5, speed_ratio=8.0, accommodation=1.5),
        dict(angle_of_attack_rad=0.5, speed_ratio=8.0, two_sided=1),  # type: ignore[arg-type]
    ):
        with pytest.raises(ValueError):
            sentman_flat_plate(**kwargs)

    # Dynamic atmosphere contract bridge
    bridge = DynamicAdapterBridge(DefaultAtmosphere())
    r_sea = geodetic_to_ecef(0.0, 0.0, 0.0)
    rho = bridge.density_at("earth", r_sea, "2025-01-01T00:00:00Z", SpaceWeather(120, 130, 10))
    assert rho == pytest.approx(1.225, rel=1e-4)
    with pytest.raises(ValueError):
        SpaceWeather(f107=True)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        SpaceWeather(ap=-1.0)
    with pytest.raises(ValueError):
        bridge.density_at("earth", [math.nan, 0.0, 0.0], "2025-01-01T00:00:00Z")
