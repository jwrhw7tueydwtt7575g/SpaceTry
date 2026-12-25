"""Offline, measured evidence. Each row is a comparison or an explicit omission."""

import json
import math
import threading
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path

import numpy as np

from .. import design as design_tools
from ..actuators import engine, rcs, wheel_rate
from ..aerodynamics import sentman_flat_plate
from ..attitude import derivative, gravity_gradient
from ..config import Config
from ..conjunction import alfano_pc_2d, conjunction_risk
from ..constants import AU, BODIES_3D, G0, SOURCES
from ..earth_orientation import (
    earth_rotation_angle,
    ecef_to_geodetic,
    geodetic_to_ecef,
    iau1976_precession_matrix,
)
from ..filter_consistency import chi2_ppf, run_orbit_ekf_consistency
from ..forces import (
    Analytic,
    air,
    density,
    drag,
    gravity,
    perturbations,
    radiation,
    third,
    total,
)
from ..frames import cartesian, elements, matrix, time_scales
from ..geomagnetic import GeomagneticModel, magnetic_potential_and_field_ecef
from ..gravity_field import SphericalHarmonicField, pines_gravity
from ..identity import digest, identity
from ..uq import sobol_indices
from ..integrator import Solver
from ..missions import simulate
from ..spacecraft import Vehicle
from ..state import ATTITUDE_ATOL, ORBIT_ATOL
from .capabilities import capability_matrix
from .full_force import failure_row, load_external_source, verify_fixture

LOCK = threading.Lock()
FIXTURE = "d3c5e683214053c18d948b380a96e70c9c94b2de45b5c3e409ab544b46c6b420"


def validation():
    with LOCK:
        path, expected, raw, file_digest, fixture_error = load_external_source()
        key = digest(
            {
                **identity(),
                "external_fixture": {
                    "file": path.name,
                    "sha256": file_digest,
                    "expected": expected,
                    "present": raw is not None or fixture_error is not None,
                    "error": fixture_error,
                },
            }
        )
        return _suite_with_source(
            key, path.name, expected, raw, file_digest, fixture_error
        )


def propagate(y, duration, degree=0, step=120, tol=1e-10, fixed=False, atol=None):
    b = BODIES_3D["earth"]
    y_arr = np.asarray(y, dtype=float)
    if atol is None and not fixed and y_arr.shape == (6,):
        atol = ORBIT_ATOL
    solver = Solver(tol, step, fixed, atol=atol)

    def rhs(t, x):
        return np.concatenate((x[3:], gravity(x[:3], b, degree)[0]))

    t = 0.0
    rows = [y]
    while t < duration:
        seg = solver.advance(rhs, t, y, duration)
        y = seg.y1
        t = seg.end
        rows.append(y)
    return np.array(rows)


def _suite_with_source(
    key, path_name, expected_sha256, raw, file_digest, fixture_error
):
    result = suite(key)
    if (
        result["external_fixture"]["source"] == path_name
        and result["external_fixture"]["sha256"] == file_digest
        and result["external_fixture"]["error"] == fixture_error
    ):
        return result
    suite.cache_clear()
    return _build_suite(
        key, path_name, expected_sha256, raw, file_digest, fixture_error
    )


@lru_cache(maxsize=2)
def suite(key):
    path, expected_sha256, raw, file_digest, fixture_error = load_external_source()
    return _build_suite(
        key, path.name, expected_sha256, raw, file_digest, fixture_error
    )


def _build_suite(key, path_name, expected_sha256, raw, file_digest, fixture_error):
    rows = []

    def check(name, value, ref, tol, unit_name, source, category=None):
        value = float(value)
        ref = float(ref)
        delta = abs(value - ref)
        if category is None:
            category = (
                "solution_verification"
                if source == "integrator"
                else "model_form"
                if source in ("oracle", "density", "ephemeris")
                else "code_verification"
            )
        rows.append(
            dict(
                name=name,
                measured=value,
                reference=ref,
                delta=delta,
                tolerance=tol,
                unit=unit_name,
                source=source,
                category=category,
                status="PASS" if delta <= tol else "FAIL",
            )
        )

    def skip(name, reason, category=None):
        if category is None:
            category = (
                "not_supported" if "hardware" in name.lower() else "external_pending"
            )
        rows.append(
            dict(name=name, status="SKIPPED", reason=reason, category=category)
        )

    for name, radius, mu, g, escape, h, speed in [
        ("earth", 6371008.4, 398600.435507, 9.82022, 11186.13, 400, 7672.59),
        ("moon", 1737400.0, 4902.800118, 1.62422, 2375.68, 100, 1633.5),
        ("mars", 3389500.0, 42828.37362, 3.72787, 5027.05, 250, 3430.40),
    ]:
        b = BODIES_3D[name]
        source = "satellites" if name == "moon" else "planets"
        check(name + " radius", b.radius, radius, 0.1, "m", source)
        check(
            name + " GM",
            b.mu / 1e9,
            mu,
            1e-6,
            "km³/s²",
            "satellites" if name == "mars" else "mu",
        )
        check(
            name + " surface g",
            np.linalg.norm(gravity(np.array([b.radius, 0, 0]), b)[0]),
            g,
            1e-4,
            "m/s²",
            source,
        )
        check(
            name + " escape",
            math.sqrt(2 * b.mu / b.radius),
            escape,
            0.05,
            "m/s",
            source,
        )
        check(
            name + " circular speed",
            np.linalg.norm(cartesian(b.mu, b.radius + h * 1000, 0, 0, 0, 0, 0)[1]),
            speed,
            0.05,
            "m/s",
            source,
        )
    for name, expected_j2 in [("moon", 0.00020324), ("mars", 0.0019586)]:
        check(
            name + " J2 normalization",
            BODIES_3D[name].zonals[0],
            expected_j2,
            expected_j2 * 0.001,
            "ratio",
            name + "_zonals",
        )
    b = BODIES_3D["earth"]
    r = b.radius + 400000
    v = math.sqrt(b.mu / r)
    period = math.tau * r / v
    check("LEO period", period / 60, 92.4, 0.03, "min", "mu")
    check(
        "GEO period",
        math.tau * math.sqrt(42164000**3 / b.mu) / 3600,
        23.934,
        0.001,
        "h",
        "mu",
    )
    initial = np.array([r, 0, 0, 0, v, 0])
    long = propagate(initial, period * 10)
    energy = (long[:, 3:] ** 2).sum(axis=1) / 2 - b.mu / np.linalg.norm(
        long[:, :3], axis=1
    )
    moment = np.linalg.norm(np.cross(long[:, :3], long[:, 3:]), axis=1)
    for name, series in [("energy", energy), ("angular momentum", moment)]:
        check(
            "10 orbits · " + name,
            max(abs(series / series[0] - 1)),
            0,
            2e-8,
            "fraction",
            "integrator",
        )

    def error(**kw):
        return np.linalg.norm(propagate(initial, period, **kw)[-1, :3] - initial[:3])

    check(
        "RK4 halving order",
        math.log2(
            error(step=period / 100, fixed=True) / error(step=period / 200, fixed=True)
        ),
        4,
        0.3,
        "order",
        "integrator",
    )
    check(
        "Adaptive error ratio 1e−10 / 1e−6",
        error(tol=1e-10) / error(tol=1e-6),
        0,
        0.05,
        "ratio",
        "integrator",
    )
    # Phase 1: verify Hairer-Nørsett-Wanner DOPRI5 quartic dense-output order and endpoints.
    dense_errs = []
    for step_h in (0.4, 0.2):
        ds = Solver(0.99, step_h, fixed=False, atol=1e6)
        seg = ds.advance(lambda t, y: y, 0.0, np.array([1.0]), step_h)
        dense_errs.append(
            max(
                abs(float(seg.at(u * step_h)[0]) - math.exp(u * step_h))
                for u in (0.25, 0.5, 0.75)
            )
        )
    check(
        "DOPRI5 quartic dense output order",
        math.log2(dense_errs[0] / dense_errs[1]),
        4.6,
        0.6,
        "order",
        "integrator",
    )
    ds_end = Solver(1e-10, 0.2, fixed=False, atol=1e-12)
    seg_end = ds_end.advance(lambda t, y: y, 0.0, np.array([1.0]), 0.2)
    endpoint_err = max(
        abs(float(seg_end.at(0.0)[0]) - 1.0),
        abs(float(seg_end.at(seg_end.end)[0]) - float(seg_end.y1[0])),
    )
    check(
        "DOPRI5 dense endpoint consistency",
        endpoint_err,
        0.0,
        1e-12,
        "state",
        "integrator",
    )
    # Phase 1: eccentric e=0.7 Kepler check with per-state ORBIT_ATOL.
    a_ecc = 20000000.0
    e_ecc = 0.7
    inc_ecc = 0.5
    state_ecc = np.concatenate(cartesian(b.mu, a_ecc, e_ecc, inc_ecc, 0, 0, 0))
    dur_ecc = math.pi * math.sqrt(a_ecc**3 / b.mu)
    m_ecc = 1.2
    ee = m_ecc
    for _ in range(16):
        ee -= (ee - e_ecc * math.sin(ee) - m_ecc) / (1 - e_ecc * math.cos(ee))
    analytic_ecc = a_ecc * np.array(
        [
            math.cos(ee) - e_ecc,
            math.sqrt(1 - e_ecc**2) * math.sin(ee) * math.cos(inc_ecc),
            math.sqrt(1 - e_ecc**2) * math.sin(ee) * math.sin(inc_ecc),
        ]
    )
    check(
        "Eccentric e=0.7 Kepler position",
        np.linalg.norm(
            propagate(state_ecc, m_ecc * dur_ecc / math.pi, tol=1e-10)[-1, :3]
            - analytic_ecc
        ),
        0,
        0.5,
        "m",
        "integrator",
    )
    # Phase 1: verify mixed-unit atol tracks small attitude/wheel states alongside large position.
    mixed_atol = np.array([1e-3, 1e-9, 1e-9])
    ms = Solver(1e-8, 25.0, fixed=False, atol=mixed_atol)
    ym = np.array([7e6, 1e-4, 0.0])
    tm = 0.0

    def mixed_rhs(t, y):
        return np.array([7500.0 + 1e-3 * math.sin(0.05 * t), 2.5e-7 * math.cos(0.05 * t), 1e-5])

    while tm < 100.0:
        segm = ms.advance(mixed_rhs, tm, ym, 100.0)
        tm = segm.end
        ym = segm.y1
    omega_ref = 1e-4 + (2.5e-7 / 0.05) * math.sin(0.05 * 100.0)
    check(
        "Mixed-unit small-state tracking",
        abs(ym[1] - omega_ref),
        0.0,
        1e-7,
        "rad/s",
        "integrator",
    )
    a = 8000000.0
    e = 0.1
    inc = 0.8
    state = np.concatenate(cartesian(b.mu, a, e, inc, 0, 0, 0))
    check(
        "Vis viva",
        state[3:] @ state[3:],
        b.mu * (2 / (a * (1 - e)) - 1 / a),
        1e-6,
        "m²/s²",
        "mu",
    )
    duration = math.pi * math.sqrt(a**3 / b.mu)
    end = propagate(state, duration)[-1]
    check("Apoapsis radius", np.linalg.norm(end[:3]), a * (1 + e), 0.1, "m", "mu")
    # Kepler equation at a non-apsidal epoch, independent eccentric-anomaly solution.
    E = 1.2
    for _ in range(9):
        E -= (E - e * math.sin(E) - 1.2) / (1 - e * math.cos(E))
    analytic = a * np.array(
        [
            math.cos(E) - e,
            math.sqrt(1 - e**2) * math.sin(E) * math.cos(inc),
            math.sqrt(1 - e**2) * math.sin(E) * math.sin(inc),
        ]
    )
    check(
        "Kepler position",
        np.linalg.norm(propagate(state, 1.2 * duration / math.pi)[-1, :3] - analytic),
        0,
        0.1,
        "m",
        "mu",
    )
    expected = (
        -1.5
        * math.sqrt(b.mu / a**3)
        * b.zonals[0]
        * (b.reference_radius / (a * (1 - e**2))) ** 2
        * math.cos(inc)
    )
    for n in (0, 2):
        z = propagate(state, 8 * duration, degree=n, tol=1e-9)[-1]
        rate = elements(b.mu, z[:3], z[3:])[3] / (8 * duration)
        check(
            "Nodal rate degree " + str(n),
            rate,
            expected if n else 0,
            abs(expected) * 0.025,
            "rad/s",
            "j2_rate",
        )
    for km, rho in [
        (0, 1.225),
        (10, 0.41351),
        (20, 0.08891),
        (50, 0.0010269),
        (80, 1.8458e-5),
    ]:
        check(
            f"USSA {km} km",
            density("earth", km * 1000),
            rho,
            rho * 1e-5,
            "kg/m³",
            "density",
        )
    check(
        "Mars density at scale height",
        density("mars", 11100),
        0.00735759,
        1e-7,
        "kg/m³",
        "assumption",
    )
    check(
        "Drag sign and scale",
        drag(np.array([100.0, 0, 0]), 1.225, 0.02)[0][0],
        -122.5,
        1e-8,
        "m/s²",
        "drag",
    )
    check(
        "Rotating air",
        air(initial[:3], initial[3:], b)[1],
        v - 493.749,
        1,
        "m/s",
        "planets",
    )
    check(
        "Sunlight pressure",
        radiation(initial[:3], np.array([AU + r, 0, 0]), b.radius, 1)[0][0],
        -4.54e-6,
        1e-8,
        "m/s²",
        "assumption",
    )
    theta = 0.1
    q_tilt = np.array([math.cos(theta / 2), 0.0, 0.0, math.sin(theta / 2)])
    inertia_g = np.diag([20.0, 25.0, 30.0])
    rr = np.array([r, 0.0, 0.0])
    gg = gravity_gradient(rr, q_tilt, inertia_g, b.mu)
    expected_gg = (
        3.0
        * b.mu
        / r**3
        * math.cos(theta)
        * (-math.sin(theta))
        * (25.0 - 20.0)
    )
    check(
        "Gravity-gradient restoring torque",
        gg[2],
        expected_gg,
        1e-15,
        "N m",
        "gnc",
    )
    geo_radius = (b.mu / b.spin**2) ** (1 / 3)
    check(
        "Hohmann LEO–GEO delta-v",
        design_tools.hohmann(b.mu, b.radius + 200000.0, geo_radius)[
            "result"
        ]["total_delta_v_mps"],
        3900.0,
        60.0,
        "m/s",
        "design",
    )
    check(
        "Sun-synchronous inclination at 700 km",
        design_tools.sun_synchronous_inclination(
            b.mu, b.radius, b.zonals[0], b.radius + 700000.0
        )["result"]["inclination_deg"],
        98.2,
        0.3,
        "deg",
        "design",
    )
    quarter_radius = 7000000.0
    quarter_time = math.pi / 2 * math.sqrt(quarter_radius**3 / b.mu)
    lambert_leg = design_tools.lambert(
        b.mu,
        [quarter_radius, 0.0, 0.0],
        [0.0, quarter_radius, 0.0],
        quarter_time,
    )["result"]
    check(
        "Lambert 90° circular velocity",
        np.linalg.norm(
            np.array(lambert_leg["v1_mps"])
            - np.array([0.0, math.sqrt(b.mu / quarter_radius), 0.0])
        ),
        0.0,
        1e-4,
        "m/s",
        "design",
    )
    check(
        "FSPL 12 GHz at 35,786 km",
        design_tools.fspl(12e9, 35786000.0)["result"]["fspl_db"],
        205.1,
        0.2,
        "dB",
        "link",
    )
    flight = simulate(Config(duration=period, tolerance=1e-9))
    check(
        "Eclipse crossings",
        sum("eclipse" in x["name"] for x in flight["events"]),
        2,
        0,
        "count",
        "assumption",
    )
    check(
        "Battery draw during eclipse",
        min(
            0,
            min(
                y["battery_wh"] - x["battery_wh"]
                for x, y in zip(flight["history"], flight["history"][1:])
                if x["eclipse"] and y["eclipse"]
            ),
        ),
        -75 * period / 360 / 3600,
        0.005,
        "Wh/sample",
        "assumption",
    )
    v0 = Vehicle()
    initial_mass = v0.dry + v0.fuel
    check(
        "Engine mass flow",
        engine(v0, 0, 1)[2],
        250 / (310 * 9.80665),
        1e-12,
        "kg/s",
        "rocket",
    )
    check(
        "Initial thrust to weight",
        v0.thrust / (initial_mass * b.mu / b.radius**2),
        0.20366,
        0.0001,
        "ratio",
        "rocket",
    )
    burn = simulate(
        Config(mission="finite", duration=10, burn_s=10, stage_s=5, drop_kg=10)
    )
    cost = 2500 / (310 * 9.80665)
    check(
        "Finite burn mass", burn["summary"]["fuel_used_kg"], cost, 1e-7, "kg", "rocket"
    )
    forward = simulate(
        Config(mission="finite", duration=1, burn_s=1, body_engine=True, step=0.1)
    )
    coast = simulate(Config(duration=1, step=0.1))
    measured = forward["history"][-1]["v"][0] - coast["history"][-1]["v"][0]
    ideal = G0 * v0.isp * math.log(initial_mass / (initial_mass - 250 / (v0.isp * G0)))
    check("Finite burn speed increment", measured, ideal, 1e-5, "m/s", "rocket")
    check(
        "Separation",
        burn["history"][-1]["mass_kg"],
        initial_mass - cost - 10,
        1e-7,
        "kg",
        "rocket",
    )
    for name in ("orbiter", "launcher"):
        c = Config(mission="impulse", preset=name, duration=1, delta_v=30)
        final = simulate(c)["history"][0]["mass_kg"]
        vehicle = c.craft()
        check(
            "Impulse " + name,
            G0 * vehicle.isp * math.log((vehicle.dry + vehicle.fuel) / final),
            30,
            1e-7,
            "m/s",
            "rocket",
        )
    for forced in (False, True):
        inertia = np.diag([2.0, 3.0, 4.0])
        w = np.array([0.1, 0.2, 0.3]) if not forced else np.zeros(3)
        y = np.r_[1.0, 0, 0, 0, w]
        moment = inertia @ w

        def spin(t, y):
            return np.concatenate(
                derivative(
                    y[:4],
                    y[4:],
                    np.zeros(3),
                    inertia,
                    np.array([0.0, 0.0, 0.2 * forced]),
                    np.zeros(3),
                )
            )

        solver = Solver(1e-10, 0.25, atol=ATTITUDE_ATOL)
        t = 0
        while t < 10:
            seg = solver.advance(spin, t, y, 10)
            t = seg.end
            y = seg.y1
        if forced:
            check("Constant torque", y[-1], 0.5, 1e-9, "rad/s", "gnc")
        else:
            check(
                "Torque-free inertial momentum",
                np.linalg.norm(matrix(y[:4]) @ inertia @ y[4:] - moment),
                0,
                1e-8,
                "N m s",
                "gnc",
            )
            check("Quaternion norm", np.linalg.norm(y[:4]), 1, 1e-8, "ratio", "gnc")
    hdot = wheel_rate(v0, np.zeros(3), np.ones(3), 1.0)
    dw = derivative([1, 0, 0, 0], np.zeros(3), np.zeros(3), inertia, np.zeros(3), hdot)[
        1
    ]
    check(
        "Wheel momentum exchange",
        np.linalg.norm(inertia @ dw + hdot),
        0,
        1e-12,
        "N m",
        "gnc",
    )
    check("Sub-bit RCS", rcs(1, 0.002, 1, 0.01), 0, 0, "N s", "assumption")
    fall = simulate(
        Config(
            mission="descent",
            body="moon",
            altitude_km=0.1,
            duration=6,
            vehicle={"fuel": 0},
        )
    )
    g = 1.62422
    check(
        "Vacuum fall contact",
        fall["summary"]["elapsed_s"],
        (math.sqrt(30**2 + 200 * g) - 30) / g,
        0.001,
        "s",
        "mu",
    )
    impact = fall["history"][-1]
    moon = BODIES_3D["moon"]
    expected_v2 = 30**2 + 2 * moon.mu * (1 / moon.radius - 1 / (moon.radius + 100.0))
    check(
        "Vacuum energy at impact",
        np.linalg.norm(impact["v"]) ** 2,
        expected_v2,
        1e-3,
        "m²/s²",
        "mu",
    )
    check(
        "Impact localization",
        fall["summary"]["final_altitude_m"],
        0,
        1e-4,
        "m",
        "integrator",
    )
    check(
        "Hard touchdown rejected",
        int(fall["summary"]["success"]),
        0,
        0,
        "boolean",
        "assumption",
    )
    from spaceforge_mvp.mission.bodies import BODIES
    from spaceforge_mvp.mission.params import MissionSpec
    from spaceforge_mvp.mission.physics import MissionSim

    sim = MissionSim(
        MissionSpec(goal_type="orbit_insertion", target_altitude_km=400),
        BODIES["earth"],
    )
    sim.vel[:] = [0.0, -v]
    y = np.r_[sim.pos, 0.0, sim.vel, 0.0]
    for _ in range(60):
        sim.step(0.0, 0.0, 1.0)
    check(
        "Planar Studio coast",
        np.linalg.norm(sim.pos - propagate(y, 60)[-1, :2]),
        0,
        0.01,
        "m",
        "integrator",
    )
    # Regression row for Mars third-body composition: Sun + Earth, never the
    # Earth's Moon. The manual sum uses the same differential formula directly.
    mars = BODIES_3D["mars"]
    mr = np.array([mars.radius + 250000.0, 0.0, 0.0])
    ep = Analytic()
    mars_third = sum(
        (
            third(mr, ep.position(name, "mars", 0.0), BODIES_3D[name].mu)[0]
            for name in ("sun", "earth")
        ),
        np.zeros(3),
    )
    mars_acc, _ = total(
        perturbations("mars", 0, 0, 0, True, 0), 0.0, mr, np.zeros(3), 1.0
    )
    check(
        "Mars third-body composition",
        np.linalg.norm(mars_acc - gravity(mr, mars)[0] - mars_third),
        0,
        1e-12,
        "m/s²",
        "ephemeris",
    )
    # Provisional post-2017 UTC coverage is an explicit assumption, not a
    # verified future leap-second schedule.
    check(
        "Provisional TAI-UTC offset at 2030",
        int(time_scales("2030-01-01T00:00:00Z")["TAI"].endswith("37")),
        1,
        0,
        "boolean",
        "assumption",
    )
    # Phase 2: IERS 2010 ERA, IAU 1976 precession, WGS-84, Pines (1973), Sentman (1961).
    check(
        "IERS 2010 ERA at J2000",
        math.degrees(earth_rotation_angle(2451545.0)),
        280.46061837504,
        1e-9,
        "deg",
        "gmst",
        category="code_verification",
    )
    prec = iau1976_precession_matrix(0.25)
    check(
        "IAU 1976 precession orthogonality",
        np.linalg.norm(prec.T @ prec - np.eye(3)),
        0.0,
        1e-14,
        "matrix",
        "assumption",
        category="code_verification",
    )
    wgs_err = max(
        abs(ecef_to_geodetic(geodetic_to_ecef(lat, lon, h))[2] - h)
        for lat, lon, h in (
            (0.0, 0.0, 0.0),
            (51.6, -0.1, 120.0),
            (90.0, 0.0, 500.0),
            (-89.99, 123.4, 2800.0),
        )
    )
    check(
        "WGS-84 geodetic round-trip",
        wgs_err,
        0.0,
        1e-6,
        "m",
        "planets",
        category="code_verification",
    )
    zf = SphericalHarmonicField.from_zonals(b.mu, b.reference_radius, b.zonals)
    pines_zonal_err = max(
        float(
            np.linalg.norm(pines_gravity(pt, zf, degree=6)[1] - gravity(pt, b, degree=6)[0])
        )
        for pt in (
            np.array([4e6, 3e6, 5e6]),
            np.array([0.0, 0.0, 7e6]),
            np.array([0.0, 0.0, -7e6]),
        )
    )
    check(
        "Pines zonal degree-6 parity",
        pines_zonal_err,
        0.0,
        1e-12,
        "m/s²",
        "zonals",
        category="code_verification",
    )
    c_t = np.zeros((5, 5))
    s_t = np.zeros((5, 5))
    c_t[0, 0] = 1.0
    c_t[2, 2], s_t[2, 2] = 2.4e-6, -1.4e-6
    c_t[3, 1], s_t[3, 1] = 2.0e-6, 2.5e-7
    c_t[4, 4], s_t[4, 4] = -1.9e-7, 3.1e-7
    tf = SphericalHarmonicField(b.mu, b.reference_radius, 4, c_t, s_t)
    pole = np.array([0.0, 0.0, 7e6])
    _, acc_pole = pines_gravity(pole, tf)
    fd_pole = np.array(
        [
            (
                pines_gravity(pole + np.eye(3)[k], tf)[0]
                - pines_gravity(pole - np.eye(3)[k], tf)[0]
            )
            / 2.0
            for k in range(3)
        ]
    )
    check(
        "Pines tesseral polar gradient",
        np.linalg.norm(acc_pole - fd_pole) / np.linalg.norm(fd_pole),
        0.0,
        1e-7,
        "fraction",
        "zonals",
        category="code_verification",
    )
    edge = sentman_flat_plate(0.0, 8.0, 300.0, 900.0)
    check(
        "Sentman edge-on skin friction",
        edge["ct"],
        2.0 / (math.sqrt(math.pi) * 8.0),
        1e-12,
        "coeff",
        "drag",
        category="code_verification",
    )
    # Phase 3: Alfano Pc, Sobol Ishigami, chi-square quantiles, geomagnetic SH, OrbitEKF NIS.
    pc_iso = alfano_pc_2d(0.0, 0.0, 20.0, 20.0, 10.0)
    pc_exact = 1.0 - math.exp(-(10.0**2) / (2.0 * 20.0**2))
    check(
        "Alfano isotropic 2D Pc",
        pc_iso,
        pc_exact,
        1e-12,
        "probability",
        "assumption",
        category="code_verification",
    )
    dil = conjunction_risk(
        [100.0, 0.0, 0.0],
        [0.0, 14000.0, 0.0],
        np.diag([500.0**2, 100.0**2, 200.0**2]),
        10.0,
    )
    check(
        "Alfano dilution bound",
        float(dil["pc_max"] >= dil["pc"] and dil["dilution_warning"]),
        1.0,
        0.0,
        "boolean",
        "assumption",
        category="code_verification",
    )
    sob = sobol_indices(
        lambda x: math.sin(x[0]) + 7.0 * (math.sin(x[1]) ** 2) + 0.1 * (x[2] ** 4) * math.sin(x[0]),
        [(-math.pi, math.pi)] * 3,
        n_base=4096,
        seed=7,
    )
    ishigami_s1 = [0.313905, 0.442411, 0.0]
    ishigami_st = [0.557589, 0.442411, 0.243684]
    max_sob_err = max(
        [abs(a - b_) for a, b_ in zip(sob["first_order"], ishigami_s1)]
        + [abs(a - b_) for a, b_ in zip(sob["total_order"], ishigami_st)]
    )
    check(
        "Saltelli/Jansen Sobol Ishigami",
        max_sob_err,
        0.0,
        0.06,
        "index",
        "assumption",
        category="solution_verification",
    )
    check(
        "Chi-square 95% upper quantile (dof=6)",
        chi2_ppf(0.975, 6),
        14.44937533544792,
        1e-5,
        "chi2",
        "assumption",
        category="code_verification",
    )
    gg = np.zeros((4, 4))
    gh = np.zeros((4, 4))
    gg[1, 0], gg[1, 1], gh[1, 1] = -29400.0, -1450.0, 4650.0
    gg[2, 0], gg[2, 2], gh[2, 2] = -2500.0, 1680.0, -300.0
    gg[3, 1], gh[3, 3] = -2300.0, -500.0
    gm = GeomagneticModel(3, (2025.0,), gg[None], gh[None])
    gpt = np.array([4.1e6, -2.8e6, 5.1e6])
    _, b_sh = magnetic_potential_and_field_ecef(gpt, gm)
    b_fd = np.array(
        [
            -(
                magnetic_potential_and_field_ecef(gpt + np.eye(3)[k], gm)[0]
                - magnetic_potential_and_field_ecef(gpt - np.eye(3)[k], gm)[0]
            )
            / 2.0
            for k in range(3)
        ]
    )
    check(
        "Geomagnetic SH gradient B=-grad(V)",
        np.linalg.norm(b_sh - b_fd) / np.linalg.norm(b_fd),
        0.0,
        1e-7,
        "fraction",
        "assumption",
        category="code_verification",
    )
    ekf_cons = run_orbit_ekf_consistency(
        Config(mission="leo", duration=300.0, degree=0),
        seeds=(1, 2, 3, 4, 5),
        sample_count=20,
        pos_sigma_m=10.0,
        vel_sigma_mps=0.1,
        accel_sigma_mps2=1e-5,
    )
    check(
        "OrbitEKF multi-seed NIS consistency",
        float(ekf_cons["summary"]["within_bounds"]),
        1.0,
        0.0,
        "boolean",
        "gnc",
        category="solution_verification",
    )
    fixture = Path(__file__).with_name("reference.json")
    if not fixture.exists():
        skip("CSPICE fixture", "Requires external generation")
    elif identity()["fixture_sha256"] != FIXTURE:
        rows.append(
            dict(
                name="CSPICE fixture integrity",
                status="FAIL",
                reason="SHA-256 mismatch",
            )
        )
    else:
        data = json.loads(fixture.read_text())
        for case in data["coast"]:
            end = propagate(np.array(data["initial"]) * 1000, case["t"])[-1]
            diff = end - np.array(case["state"]) * 1000
            check(
                f"CSPICE {case['t']} s position",
                np.linalg.norm(diff[:3]),
                0,
                0.2,
                "m",
                "oracle",
            )
            check(
                f"CSPICE {case['t']} s velocity",
                np.linalg.norm(diff[3:]),
                0,
                0.0002,
                "m/s",
                "oracle",
            )
        for case in data["vectors"]:
            actual = Analytic().position(case["body"], "earth", case["days"]) / 1000
            check(
                f"DE432s {case['body']} day {case['days']}",
                np.linalg.norm(actual - case["km"]) / np.linalg.norm(case["km"]),
                0,
                0.03 if case["body"] == "moon" else 0.01,
                "fraction",
                "ephemeris",
            )
    skip("Hardware correlation", "Requires independent flight hardware measurements")
    if fixture_error is not None:
        rows.append(failure_row("External full-force fixture", fixture_error))
    elif raw is None:
        skip(
            "External full-force validation",
            "Requires independent review and explicit selection of a multi-force trajectory fixture "
            "(set SPACEFORGE_FULL_FORCE_FIXTURE and reviewed SPACEFORGE_FULL_FORCE_SHA256)",
        )
    else:
        rows.extend(verify_fixture(raw, expected_sha256))
    capabilities = capability_matrix()
    open_gaps = [
        dict(name=row["name"], status=row["status"], reason=row.get("reason", ""))
        for row in rows
        if row["status"] in ("SKIPPED", "FAIL")
    ] + [
        dict(
            name=item["id"],
            status="UNSUPPORTED"
            if item["support"] == "not_supported"
            else "EXTERNAL_PENDING",
            reason=item["limitation"],
        )
        for item in capabilities["items"]
        if item["support"] == "not_supported"
        or item["verification"] == "external_pending"
    ]
    return dict(
        checks=rows,
        generated=datetime.now(timezone.utc).isoformat(),
        version_hash=key,
        identity=identity(),
        sources=SOURCES,
        counts={
            s: sum(r["status"] == s for r in rows) for s in ("PASS", "FAIL", "SKIPPED")
        },
        capabilities=capabilities,
        open_gaps=open_gaps,
        external_fixture=dict(
            source=path_name,
            present=raw is not None or fixture_error is not None,
            sha256=file_digest,
            expected_sha256=expected_sha256 or None,
            bound_to_expected=bool(expected_sha256)
            and fixture_error is None
            and raw is not None
            and file_digest == expected_sha256,
            error=fixture_error,
        ),
    )
