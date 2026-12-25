"""Offline integrator benchmark: legacy scalar floor vs. mixed atol/rtol and dense output.

Pure NumPy by default. SciPy enables the optional DOP853 comparison and long-arc study.

Decision support only. Not flight certification.
"""

from __future__ import annotations

import json
import math
import time

import numpy as np

from spaceforge_mvp.analysis.config import Config
from spaceforge_mvp.analysis.constants import BODIES_3D
from spaceforge_mvp.analysis.forces import gravity
from spaceforge_mvp.analysis.frames import cartesian
from spaceforge_mvp.analysis.integrator import HighOrderSolver, Solver
from spaceforge_mvp.analysis.missions import simulate
from spaceforge_mvp.analysis.state import ORBIT_ATOL, STATE_ATOL

NOTICE = "Decision support only. Not flight certification."


def _two_body_rhs(body):
    def rhs(t, y):
        return np.concatenate((y[3:], gravity(y[:3], body)[0]))

    return rhs


def _energy(mu, y):
    return 0.5 * float(y[3:] @ y[3:]) - mu / float(np.linalg.norm(y[:3]))


def _ang_mom(y):
    return float(np.linalg.norm(np.cross(y[:3], y[3:])))


def _scipy_dop853(rhs, y0, duration):
    try:
        from scipy.integrate import solve_ivp
    except ImportError:
        return None
    sol = solve_ivp(
        rhs,
        (0.0, duration),
        y0,
        method="DOP853",
        rtol=1e-13,
        atol=1e-14,
    )
    if not sol.success:
        raise RuntimeError(sol.message)
    return sol.y[:, -1]


def _run_orbit(rhs, mu, y0, duration, solver):
    y = y0.copy()
    t = 0.0
    t0 = time.perf_counter()
    while t < duration:
        seg = solver.advance(rhs, t, y, duration)
        y = seg.y1
        t = seg.end
    wall = time.perf_counter() - t0
    e0 = _energy(mu, y0)
    h0 = _ang_mom(y0)
    return dict(
        pos_closure_err_m=float(np.linalg.norm(y[:3] - y0[:3])),
        vel_closure_err_mps=float(np.linalg.norm(y[3:] - y0[3:])),
        energy_rel_drift=abs(_energy(mu, y) - e0) / abs(e0),
        ang_mom_rel_drift=abs(_ang_mom(y) - h0) / h0,
        wall_s=round(wall, 5),
        final_state=y.tolist(),
        stats=dict(solver.stats),
    )


def _dense_output_comparison(rhs, y0, r, v, period, step_s=60.0):
    solver = Solver(0.99, step_s, fixed=False, atol=1e9)
    seg = solver.advance(rhs, 0.0, y0.copy(), step_s)
    mid_t = 0.5 * seg.end
    omega = math.tau / period
    exact_pos = np.array([r * math.cos(omega * mid_t), r * math.sin(omega * mid_t), 0.0])
    quartic_err = float(np.linalg.norm(seg.at(mid_t)[:3] - exact_pos))
    seg.quartic = None
    hermite3_err = float(np.linalg.norm(seg.at(mid_t)[:3] - exact_pos))
    return dict(
        step_s=float(seg.end),
        midpoint_t_s=mid_t,
        dopri5_quartic4_err_m=quartic_err,
        hermite3_err_m=hermite3_err,
        improvement_factor=hermite3_err / max(quartic_err, 1e-30),
    )


def main():
    b = BODIES_3D["earth"]
    rhs = _two_body_rhs(b)

    r = b.radius + 400_000.0
    v = math.sqrt(b.mu / r)
    period = math.tau * r / v
    y_leo = np.array([r, 0.0, 0.0, 0.0, v, 0.0])
    ref_leo = _scipy_dop853(rhs, y_leo, 10 * period)

    leo = {}
    for label, solver in (
        ("rk4_step10s", Solver(1e-8, 10.0, fixed=True)),
        ("dopri5_legacy_rtol1e8", Solver(1e-8, 30.0, fixed=False, atol=None)),
        ("dopri5_orbit_atol_rtol1e8", Solver(1e-8, 30.0, fixed=False, atol=ORBIT_ATOL)),
        ("dopri5_orbit_atol_rtol1e10", Solver(1e-10, 30.0, fixed=False, atol=ORBIT_ATOL)),
    ):
        row = _run_orbit(rhs, b.mu, y_leo, 10 * period, solver)
        final = np.asarray(row.pop("final_state"))
        if ref_leo is not None:
            row["vs_scipy_dop853_m"] = float(np.linalg.norm(final[:3] - ref_leo[:3]))
        leo[label] = row

    a_ecc = 20_000_000.0
    r0, v0 = cartesian(b.mu, a_ecc, 0.7, 0.5, 0.0, 0.0, 0.0)
    y_ecc = np.r_[r0, v0]
    t_ecc = math.tau * math.sqrt(a_ecc**3 / b.mu)
    ref_ecc = _scipy_dop853(rhs, y_ecc, t_ecc)
    ecc = {}
    for label, solver in (
        ("dopri5_legacy_rtol1e8", Solver(1e-8, 120.0, fixed=False, atol=None)),
        ("dopri5_orbit_atol_rtol1e8", Solver(1e-8, 120.0, fixed=False, atol=ORBIT_ATOL)),
        ("dopri5_orbit_atol_rtol1e10", Solver(1e-10, 120.0, fixed=False, atol=ORBIT_ATOL)),
    ):
        row = _run_orbit(rhs, b.mu, y_ecc, t_ecc, solver)
        final = np.asarray(row.pop("final_state"))
        if ref_ecc is not None:
            row["vs_scipy_dop853_m"] = float(np.linalg.norm(final[:3] - ref_ecc[:3]))
        ecc[label] = row

    # Small-state 6DOF ADCS + gravity-gradient check (missions.py uses STATE_ATOL).
    cfg = Config(
        mission="leo",
        duration=600.0,
        adcs=True,
        gravity_gradient=True,
        initial_rate=1e-4,
        tolerance=1e-8,
    )
    sim = simulate(cfg)
    comparison = []
    if ref_leo is not None:
        for orbits in (30, 100):
            for label, method in (
                ("RK4", Solver(1e-10, 30, fixed=True)),
                ("DP54", Solver(1e-10, 30, atol=ORBIT_ATOL)),
                ("DOP853", HighOrderSolver(1e-10, 30, ORBIT_ATOL)),
            ):
                row = _run_orbit(rhs, b.mu, y_leo, orbits*period, method)
                end = row.pop("final_state")
                row.update(orbits=orbits, method=label, phase_rad=math.atan2(end[1], end[0]))
                comparison.append(row)
    report = dict(
        long_arc_circular_400km=comparison,
        notice=NOTICE,
        scipy_reference="DOP853 (rtol=1e-13, atol=1e-14)" if ref_leo is not None else "unavailable",
        dense_output_midstep=_dense_output_comparison(rhs, y_leo, r, v, period, step_s=60.0),
        circular_leo_10_orbits=leo,
        eccentric_e07_1_orbit=ecc,
        sixdof_adcs_gg_600s=dict(
            stats=sim["stats"],
            final_altitude_m=sim["summary"]["final_altitude_m"],
            omega_end=sim["history"][-1]["omega"],
        ),
        state_atol=STATE_ATOL.tolist(),
    )
    print(json.dumps(report, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
