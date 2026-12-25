"""Bounded paired perturbations and independent seeded trajectory trials."""

from math import sqrt

import numpy as np

from .missions import simulate


def interval(k, n):
    if n < 1 or not 0 <= k <= n:
        raise ValueError("Invalid binomial counts")
    z = 1.95996398454
    p = k / n
    den = 1 + z * z / n
    mid = (p + z * z / (2 * n)) / den
    half = z * sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return [max(0.0, mid - half), min(1.0, mid + half)]


def campaign(c, cancel=lambda: False, progress=lambda f: None):
    rng = np.random.default_rng(c.seed)
    total = c.samples + 1 + 2 * len(c.dispersions)
    i = 0

    def trial(offset):
        nonlocal i
        r = simulate(c, offset, cancel, lambda x: progress((i + x) / total))
        i += 1
        progress(i / total)
        return r

    base = trial({})
    sens = {}
    for key, spread in sorted(c.dispersions.items()):
        lo, hi = [
            trial({key: sign * spread})["summary"]["final_altitude_m"]
            for sign in (-1, 1)
        ]
        sens[key] = dict(
            low_m=lo,
            high_m=hi,
            normalized=(hi - lo)
            / (2 * max(1, abs(base["summary"]["final_altitude_m"]))),
        )
    base["sensitivity"] = sens
    if not c.samples:
        return base
    runs = []
    failure = {}
    extremes = {}
    curves = []
    design = None
    if c.distribution == "lhs":
        from .uq import latin_hypercube
        if c.dispersions:
            design = latin_hypercube(c.samples, len(c.dispersions), c.seed)
        # Independent stream for Bernoulli faults.
        rng = np.random.default_rng(np.random.SeedSequence(c.seed).spawn(1)[0])
    for index in range(c.samples):
        offset = {
            k: float(s * (2 * design[index, column] - 1)) if design is not None else float(
                s
                * (
                    np.clip(rng.normal(), -3, 3)
                    if c.distribution == "normal"
                    else rng.uniform(-1, 1)
                )
            )
            for column, (k, s) in enumerate(sorted(c.dispersions.items()))
        }
        for k in ("sensor_fault", "actuator_fault", "hazard"):
            offset[k] = bool(rng.random() < getattr(c, k))
        r = trial(offset)
        s = r["summary"]
        for reason in s["violations"]:
            failure[reason] = failure.get(reason, 0) + 1
        runs.append(dict(index=index, offset=offset, **s))
        rank = (
            s["success"],
            -len(s["violations"]),
            -abs(s["final_altitude_m"] - base["summary"]["final_altitude_m"]),
        )
        for name, better in (("best", max), ("worst", min)):
            if name not in extremes or better(rank, extremes[name][0]) == rank:
                extremes[name] = (rank, dict(index=index, history=r["history"]))
        curves.append(
            ([x["t"] for x in r["history"]], [x["altitude_m"] for x in r["history"]])
        )
    count = sum(x["success"] for x in runs)
    grid = np.linspace(0, min(t[-1] for t, y in curves), 51)
    envelope = np.percentile(
        [np.interp(grid, t, y) for t, y in curves], [5, 50, 95], axis=0
    )
    base["monte_carlo"] = dict(
        n=c.samples,
        succeeded=count,
        probability=count / c.samples,
        wilson95=None if design is not None else interval(count, c.samples),
        failure_modes=failure,
        trials=runs,
        extremes={k: v[1] for k, v in extremes.items()},
        altitude_envelope=dict(
            time_s=grid.tolist(),
            p05=envelope[0].tolist(),
            p50=envelope[1].tolist(),
            p95=envelope[2].tolist(),
        ),
    )
    return base
