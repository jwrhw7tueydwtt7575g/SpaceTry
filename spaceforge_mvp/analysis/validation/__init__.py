"""Offline, measured evidence. Each row is a comparison or an explicit omission."""

import json
import math
import threading
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path

import numpy as np

from ..actuators import engine, rcs, wheel_rate
from ..attitude import derivative
from ..config import Config
from ..constants import AU, BODIES_3D, G0, SOURCES
from ..forces import Analytic, air, density, drag, gravity, radiation
from ..frames import cartesian, elements, matrix
from ..identity import digest, identity
from ..integrator import Solver
from ..missions import simulate
from ..spacecraft import Vehicle

LOCK = threading.Lock()
FIXTURE = "d3c5e683214053c18d948b380a96e70c9c94b2de45b5c3e409ab544b46c6b420"


def validation():
    with LOCK:
        return suite(digest(identity()))


def propagate(y, duration, degree=0, step=120, tol=1e-10, fixed=False):
    b = BODIES_3D["earth"]
    solver = Solver(tol, step, fixed)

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


@lru_cache(maxsize=2)
def suite(key):
    rows = []

    def check(name, value, ref, tol, unit_name, source):
        value = float(value)
        ref = float(ref)
        delta = abs(value - ref)
        rows.append(
            dict(
                name=name,
                measured=value,
                reference=ref,
                delta=delta,
                tolerance=tol,
                unit=unit_name,
                source=source,
                status="PASS" if delta <= tol else "FAIL",
            )
        )

    def skip(name, reason):
        rows.append(dict(name=name, status="SKIPPED", reason=reason))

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

        solver = Solver(1e-10, 0.25)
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
    skip(
        "External full-force validation",
        "Requires independent multi-force trajectory data",
    )
    return dict(
        checks=rows,
        generated=datetime.now(timezone.utc).isoformat(),
        version_hash=key,
        identity=identity(),
        sources=SOURCES,
        counts={
            s: sum(r["status"] == s for r in rows) for s in ("PASS", "FAIL", "SKIPPED")
        },
    )
