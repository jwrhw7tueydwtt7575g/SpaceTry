"""Uncertainty quantification: correlated sampling, LHS, Sobol, and subset simulation.

References:
- Saltelli et al. (2010), CPC 181(2):259-270 (10.1016/j.cpc.2009.09.018)
  for first-order (Saltelli) and total-order (Jansen 1999) variance-based indices.
- Au & Beck (2001), Probab. Eng. Mech. (10.1016/S0266-8920(01)00019-4)
  for Subset Simulation estimation of small failure probabilities.

All samplers are deterministic given ``seed`` and enforce strict CPU bounds.
Decision support only. Not flight certification.
"""

from __future__ import annotations

import math
from typing import Any, Callable, Dict, Sequence, Tuple

import numpy as np

NOTICE = "Decision support only. Not flight certification."


def _int_range(value: Any, name: str, lo: int, hi: int) -> int:
    if type(value) is not int or not lo <= value <= hi:
        raise ValueError(f"{name} must be an integer in [{lo}, {hi}]")
    return value


def _float_range(value: Any, name: str, lo: float, hi: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite number")
    out = float(value)
    if not math.isfinite(out) or not lo <= out <= hi:
        raise ValueError(f"{name} must be in [{lo}, {hi}]")
    return out


def sample_correlated_normal(
    mean: Any, cov: Any, n: int, seed: int = 0
) -> np.ndarray:
    """Draw ``n`` correlated Gaussian samples via Cholesky factorization."""
    count = _int_range(n, "n", 1, 50000)
    seed_i = _int_range(seed, "seed", 0, 2**32 - 1)
    mu = np.asarray(mean, dtype=float)
    if mu.ndim != 1 or mu.size == 0 or mu.size > 64 or not np.isfinite(mu).all():
        raise ValueError("mean must be a finite 1D vector of length 1–64")
    c = np.asarray(cov, dtype=float)
    if c.shape != (mu.size, mu.size) or not np.isfinite(c).all():
        raise ValueError("cov shape must match mean and be finite")
    if not np.allclose(c, c.T, rtol=1e-8, atol=1e-12):
        raise ValueError("cov must be symmetric")
    sym = 0.5 * (c + c.T)
    try:
        chol = np.linalg.cholesky(sym)
    except np.linalg.LinAlgError as exc:
        raise ValueError("cov must be strictly positive definite") from exc
    rng = np.random.default_rng(seed_i)
    z = rng.standard_normal((count, mu.size))
    return mu + z @ chol.T


def latin_hypercube(n: int, dim: int, seed: int = 0) -> np.ndarray:
    """Stratified Latin Hypercube samples on ``[0, 1)^dim``."""
    count = _int_range(n, "n", 1, 50000)
    d = _int_range(dim, "dim", 1, 64)
    seed_i = _int_range(seed, "seed", 0, 2**32 - 1)
    rng = np.random.default_rng(seed_i)
    out = np.empty((count, d), dtype=float)
    for j in range(d):
        perm = rng.permutation(count)
        jitter = rng.random(count)
        out[:, j] = (perm + jitter) / count
    return out


def sobol_indices(
    func: Callable[[np.ndarray], float],
    bounds: Sequence[Tuple[float, float]],
    n_base: int = 2048,
    seed: int = 0,
) -> Dict[str, Any]:
    """Saltelli (2010) first-order ``S_i`` and Jansen (1999) total-order ``S_Ti``.

    Requires ``n_base * (k + 2)`` scalar evaluations of ``func(x)``. Uses
    independent Latin Hypercube base matrices ``A`` and ``B`` scaled to ``bounds``.
    """
    n = _int_range(n_base, "n_base", 64, 16384)
    seed_i = _int_range(seed, "seed", 0, 2**32 - 1)
    k = len(bounds)
    if not 1 <= k <= 16:
        raise ValueError("bounds must specify 1–16 variables")
    lo = np.empty(k, dtype=float)
    hi = np.empty(k, dtype=float)
    for i, pair in enumerate(bounds):
        if len(pair) != 2:
            raise ValueError("Each bound must be (low, high)")
        a, b = pair
        if any(isinstance(x, bool) or not isinstance(x, (int, float)) for x in (a, b)):
            raise ValueError("Bounds must be finite numbers")
        fa, fb = float(a), float(b)
        if not (math.isfinite(fa) and math.isfinite(fb) and fb > fa):
            raise ValueError("Each bound requires low < high")
        lo[i], hi[i] = fa, fb

    u_all = latin_hypercube(n, 2 * k, seed=seed_i)
    a_mat = lo + (hi - lo) * u_all[:, :k]
    b_mat = lo + (hi - lo) * u_all[:, k:]

    def eval_batch(mat: np.ndarray) -> np.ndarray:
        vals = np.array([float(func(row)) for row in mat], dtype=float)
        if not np.isfinite(vals).all():
            raise ValueError("Model returned nonfinite value during Sobol sweep")
        return vals

    ya = eval_batch(a_mat)
    yb = eval_batch(b_mat)
    combined = np.concatenate((ya, yb))
    var_y = float(np.var(combined, ddof=1))
    if var_y <= 0.0:
        raise ValueError("Model output variance is zero; sensitivity indices undefined")

    s1 = []
    st = []
    for i in range(k):
        ab = a_mat.copy()
        ab[:, i] = b_mat[:, i]
        y_ab = eval_batch(ab)
        # Saltelli (2010) Eq. (2) first-order & Jansen (1999) total-order estimators
        s1_i = float(np.mean(yb * (y_ab - ya)) / var_y)
        st_i = float(0.5 * np.mean((ya - y_ab) ** 2) / var_y)
        s1.append(s1_i)
        st.append(st_i)

    return dict(
        first_order=s1,
        total_order=st,
        variance=var_y,
        mean=float(np.mean(combined)),
        n_base=n,
        evaluations=n * (k + 2),
        estimator="Saltelli2010_S1_Jansen1999_ST",
        notice=NOTICE,
    )


def subset_simulation(
    func: Callable[[np.ndarray], float],
    dim: int,
    threshold: float,
    p0: float = 0.1,
    n_level: int = 400,
    max_levels: int = 8,
    seed: int = 0,
) -> Dict[str, Any]:
    """Au & Beck (2001) Subset Simulation for ``P(func(U) >= threshold)``, ``U ~ N(0, I)``.

    Uses component-wise Modified Metropolis-Hastings (uniform proposal width 2)
    on standard normal inputs. Deterministic given ``seed``.
    """
    d = _int_range(dim, "dim", 1, 32)
    n = _int_range(n_level, "n_level", 100, 5000)
    levels = _int_range(max_levels, "max_levels", 1, 12)
    seed_i = _int_range(seed, "seed", 0, 2**32 - 1)
    p_cond = _float_range(p0, "p0", 0.05, 0.5)
    thresh = _float_range(threshold, "threshold", -1e6, 1e6)
    n_seeds = max(1, int(round(n * p_cond)))
    if n % n_seeds != 0:
        n = (n // n_seeds) * n_seeds
    steps_per_chain = n // n_seeds

    rng = np.random.default_rng(seed_i)
    samples = rng.standard_normal((n, d))
    evals = 0

    def score(u: np.ndarray) -> float:
        nonlocal evals
        val = float(func(u))
        evals += 1
        if not math.isfinite(val):
            raise ValueError("Model returned nonfinite value during subset simulation")
        return val

    scores = np.array([score(u) for u in samples], dtype=float)
    prob = 1.0
    level_thresholds = []
    reached = False

    for _ in range(levels):
        fail_frac = float(np.mean(scores >= thresh))
        if fail_frac >= p_cond:
            prob *= fail_frac
            level_thresholds.append(thresh)
            reached = True
            break
        order = np.argsort(scores)[::-1]
        cur_level = float(scores[order[n_seeds - 1]])
        if cur_level >= thresh:
            prob *= fail_frac
            level_thresholds.append(thresh)
            reached = True
            break
        prob *= n_seeds / n
        level_thresholds.append(cur_level)

        seed_states = samples[order[:n_seeds]].copy()
        seed_scores = scores[order[:n_seeds]].copy()
        next_samples = np.empty_like(samples)
        next_scores = np.empty_like(scores)
        pos = 0
        for s_idx in range(n_seeds):
            cur_u = seed_states[s_idx].copy()
            cur_g = float(seed_scores[s_idx])
            next_samples[pos] = cur_u
            next_scores[pos] = cur_g
            pos += 1
            for _step in range(1, steps_per_chain):
                cand = np.empty(d, dtype=float)
                for j in range(d):
                    prop = cur_u[j] + rng.uniform(-1.0, 1.0)
                    # Standard normal target ratio exp(-0.5*(prop^2 - cur^2))
                    log_acc = -0.5 * (prop * prop - cur_u[j] * cur_u[j])
                    if math.log(max(float(rng.random()), 1e-300)) < log_acc:
                        cand[j] = prop
                    else:
                        cand[j] = cur_u[j]
                g_cand = score(cand)
                if g_cand >= cur_level:
                    cur_u = cand
                    cur_g = g_cand
                next_samples[pos] = cur_u
                next_scores[pos] = cur_g
                pos += 1
        samples = next_samples
        scores = next_scores

    return dict(
        probability=float(prob) if reached else None,
        reached_threshold=reached,
        levels=len(level_thresholds),
        level_thresholds=level_thresholds,
        evaluations=evals,
        n_per_level=n,
        p0=p_cond,
        notice=NOTICE,
    )
