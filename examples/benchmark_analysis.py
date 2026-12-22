"""Offline wall-clock benchmark. No report, validation or disk I/O in measured interval."""

from platform import python_version
from statistics import median
from time import perf_counter

import numpy as np

from spaceforge_mvp.analysis.config import Config
from spaceforge_mvp.analysis.missions import simulate


def main():
    cfg = Config(duration=5400, degree=2, mission="orbit", step=30, tolerance=1e-8)
    simulate(cfg)
    times = []
    for _ in range(5):
        start = perf_counter()
        result = simulate(cfg)
        times.append(perf_counter() - start)
    steps = result["stats"]["accepted"]
    print(
        python_version(),
        np.__version__,
        steps,
        "accepted",
        result["stats"]["rejected"],
        "rejected",
    )
    print(
        f"Median {median(times):.4f} s. {steps / median(times):.1f} accepted steps/s."
    )


if __name__ == "__main__":
    main()
