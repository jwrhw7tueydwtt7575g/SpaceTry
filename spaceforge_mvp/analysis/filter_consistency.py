"""Bar-Shalom / Li / Kirubarajan (2001) NEES and NIS filter-consistency diagnostics.

Implements exact regularized incomplete gamma chi-square quantiles in pure
Python stdlib (no SciPy dependency) and multi-seed Monte Carlo consistency
checks over ``analysis.estimation`` filters (``OrbitEKF`` and ``AttitudeMEKF``).

Reference: Y. Bar-Shalom, X. R. Li and T. Kirubarajan, "Estimation with
Applications to Tracking and Navigation", Wiley, 2001 (ISBN 978-0471416555).

Decision support only. Not flight certification or operational navigation integrity.
"""

from __future__ import annotations

import math
from typing import Any, Dict, Iterable, List

import numpy as np

from .config import Config
from .estimation import run_attitude_mekf, run_orbit_ekf

NOTICE = "Decision support only. Not flight certification or operational navigation integrity."


def _gamma_p_series(a: float, x: float) -> float:
    term = 1.0 / a
    total = term
    for n in range(1, 300):
        term *= x / (a + n)
        total += term
        if abs(term) <= abs(total) * 1e-15:
            break
    return total * math.exp(-x + a * math.log(x) - math.lgamma(a))


def _gamma_q_cf(a: float, x: float) -> float:
    # Modified Lentz's algorithm for upper regularized incomplete gamma Q(a, x).
    tiny = 1e-300
    b = x + 1.0 - a
    c = 1.0 / tiny
    d = 1.0 / max(abs(b), tiny)
    if b < 0.0:
        d = -d
    h = d
    for i in range(1, 300):
        an = -i * (i - a)
        b += 2.0
        d = an * d + b
        if abs(d) < tiny:
            d = tiny
        c = b + an / c
        if abs(c) < tiny:
            c = tiny
        d = 1.0 / d
        delta = d * c
        h *= delta
        if abs(delta - 1.0) <= 1e-15:
            break
    return math.exp(-x + a * math.log(x) - math.lgamma(a)) * h


def chi2_cdf(x: float, dof: float) -> float:
    """Exact chi-square cumulative distribution function P(X <= x) for dof > 0."""
    if isinstance(x, bool) or isinstance(dof, bool) or not math.isfinite(x) or not math.isfinite(dof) or dof <= 0.0:
        raise ValueError("x and dof must be finite with dof > 0")
    if x <= 0.0:
        return 0.0
    a = 0.5 * float(dof)
    z = 0.5 * float(x)
    if z < a + 1.0:
        return min(1.0, max(0.0, _gamma_p_series(a, z)))
    return min(1.0, max(0.0, 1.0 - _gamma_q_cf(a, z)))


def chi2_ppf(p: float, dof: float) -> float:
    """Inverse chi-square CDF via bisection to ~1e-12 relative accuracy."""
    if isinstance(p, bool) or isinstance(dof, bool) or not (0.0 < p < 1.0) or not math.isfinite(dof) or dof <= 0.0:
        raise ValueError("p must be in (0, 1) and dof must be finite and positive")
    lo = 0.0
    hi = max(float(dof), 1.0) * 2.0
    while chi2_cdf(hi, dof) < p:
        hi *= 2.0
        if hi > 1e12:
            raise ValueError("Quantile search diverged")
    for _ in range(96):
        mid = 0.5 * (lo + hi)
        if chi2_cdf(mid, dof) < p:
            lo = mid
        else:
            hi = mid
        if hi - lo <= 1e-11 * max(1.0, hi):
            break
    return 0.5 * (lo + hi)


def evaluate_consistency(
    values: Iterable[float], dof_per_sample: int, alpha: float = 0.05
) -> Dict[str, Any]:
    """Two-sided (1 - alpha) chi-square consistency check for NEES or NIS samples."""
    if type(dof_per_sample) is not int or dof_per_sample < 1:
        raise ValueError("dof_per_sample must be a positive integer")
    if isinstance(alpha, bool) or not isinstance(alpha, (int, float)) or not (0.0 < float(alpha) < 0.5):
        raise ValueError("alpha must be in (0, 0.5)")
    arr = np.asarray(list(values), dtype=float)
    if arr.size == 0 or not np.isfinite(arr).all() or np.any(arr < 0.0):
        raise ValueError("values must be a nonempty sequence of nonnegative finite numbers")
    n = int(arr.size)
    total_dof = n * dof_per_sample
    lo = chi2_ppf(0.5 * float(alpha), total_dof) / n
    hi = chi2_ppf(1.0 - 0.5 * float(alpha), total_dof) / n
    avg = float(np.mean(arr))
    if avg < lo:
        verdict = "conservative"
    elif avg > hi:
        verdict = "overconfident"
    else:
        verdict = "consistent"
    return dict(
        count=n,
        dof_per_sample=dof_per_sample,
        alpha=float(alpha),
        mean=avg,
        lower_bound=lo,
        upper_bound=hi,
        within_bounds=(verdict == "consistent"),
        verdict=verdict,
        notice=NOTICE,
    )


def run_orbit_ekf_consistency(
    config: Config,
    seeds: Iterable[int] = (1, 2, 3, 4, 5),
    sample_count: int = 30,
    pos_sigma_m: float = 10.0,
    vel_sigma_mps: float = 0.1,
    accel_sigma_mps2: float = 1e-4,
    alpha: float = 0.05,
) -> Dict[str, Any]:
    """Aggregate OrbitEKF innovation NIS across deterministic seeds."""
    seed_list = list(seeds)
    if not 2 <= len(seed_list) <= 20 or any(type(s) is not int or s < 0 for s in seed_list):
        raise ValueError("seeds must contain 2–20 nonnegative integers")
    nis_all: List[float] = []
    per_seed = []
    for seed in seed_list:
        res = run_orbit_ekf(
            config,
            sample_count=sample_count,
            seed=seed,
            pos_sigma_m=pos_sigma_m,
            vel_sigma_mps=vel_sigma_mps,
            accel_sigma_mps2=accel_sigma_mps2,
            initial_pos_error_m=0.0,
            initial_vel_error_mps=0.0,
        )
        run_nis = [
            float(h["update"]["nis"])
            for h in res["history"][1:]
            if h["update"]["accepted"] and h["update"]["nis"] is not None
        ]
        nis_all.extend(run_nis)
        per_seed.append(
            dict(
                seed=seed,
                accepted_updates=len(run_nis),
                mean_nis=float(np.mean(run_nis)) if run_nis else None,
                final_position_error_m=res["final_position_error_m"],
            )
        )
    summary = evaluate_consistency(nis_all, dof_per_sample=6, alpha=alpha)
    return dict(
        filter="orbit_ekf",
        metric="NIS",
        seeds=seed_list,
        summary=summary,
        per_seed=per_seed,
        notice=NOTICE,
    )


def run_attitude_mekf_consistency(
    config: Config,
    seeds: Iterable[int] = (1, 2, 3, 4, 5),
    sample_count: int = 30,
    alpha: float = 0.05,
) -> Dict[str, Any]:
    """Aggregate AttitudeMEKF star-tracker NIS across deterministic seeds."""
    seed_list = list(seeds)
    if not 2 <= len(seed_list) <= 20 or any(type(s) is not int or s < 0 for s in seed_list):
        raise ValueError("seeds must contain 2–20 nonnegative integers")
    nis_all: List[float] = []
    per_seed = []
    for seed in seed_list:
        res = run_attitude_mekf(
            config,
            sample_count=sample_count,
            seed=seed,
            initial_att_error_rad=0.0,
            use_star=True,
            use_sun=False,
            use_mag=False,
        )
        run_nis = [
            float(u["nis"])
            for h in res["history"][1:]
            for u in h["updates"]
            if u["sensor"] == "star" and u["accepted"] and u["nis"] is not None
        ]
        nis_all.extend(run_nis)
        per_seed.append(
            dict(
                seed=seed,
                accepted_updates=len(run_nis),
                mean_nis=float(np.mean(run_nis)) if run_nis else None,
                final_attitude_error_deg=res["final_attitude_error_deg"],
            )
        )
    summary = evaluate_consistency(nis_all, dof_per_sample=3, alpha=alpha)
    return dict(
        filter="attitude_mekf",
        metric="NIS (star tracker)",
        seeds=seed_list,
        summary=summary,
        per_seed=per_seed,
        notice=NOTICE,
    )
