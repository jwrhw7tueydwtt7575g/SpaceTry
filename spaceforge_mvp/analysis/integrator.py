"""Dormand–Prince 5(4) with quartic continuous extension, or RK4 with cubic Hermite."""

import math
from dataclasses import dataclass

import numpy as np

A = (
    (),
    (1 / 5,),
    (3 / 40, 9 / 40),
    (44 / 45, -56 / 15, 32 / 9),
    (19372 / 6561, -25360 / 2187, 64448 / 6561, -212 / 729),
    (9017 / 3168, -355 / 33, 46732 / 5247, 49 / 176, -5103 / 18656),
    (35 / 384, 0, 500 / 1113, 125 / 192, -2187 / 6784, 11 / 84),
)
B = (5179 / 57600, 0, 7571 / 16695, 393 / 640, -92097 / 339200, 187 / 2100, 1 / 40)
# Hairer, Nørsett & Wanner (1993), Solving ODEs I, 2nd ed., Section II.6 (DOPRI5)
# 4th-order continuous-output bubble coefficients for u^2 * (1 - u)^2 * h * sum(D_i * k_i).
D = (
    -12715105075 / 11282082432,
    0.0,
    87487479700 / 32700410799,
    -10690763975 / 1880347072,
    701980252875 / 199316789632,
    -1453857185 / 822651844,
    69997945 / 29380423,
)


def _validate_positive_number(value, name, upper=None):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"Invalid {name}")
    out = float(value)
    if not math.isfinite(out) or out <= 0 or (upper is not None and out > upper):
        raise ValueError(f"Invalid {name}")
    return out


def _normalize_atol(atol):
    if atol is None:
        return None
    if isinstance(atol, bool):
        raise ValueError("Invalid atol")
    if isinstance(atol, (int, float)):
        return _validate_positive_number(atol, "atol")
    if isinstance(atol, (list, tuple, np.ndarray)):
        raw = list(atol) if not isinstance(atol, np.ndarray) else atol.tolist()
        if not raw or any(
            isinstance(x, bool) or not isinstance(x, (int, float)) for x in raw
        ):
            raise ValueError("Invalid atol vector")
        arr = np.asarray(raw, dtype=float)
        if arr.ndim != 1 or not np.isfinite(arr).all() or np.any(arr <= 0):
            raise ValueError("Invalid atol vector")
        return arr.copy()
    raise ValueError("Invalid atol")


@dataclass
class Segment:
    start: float
    end: float
    y0: np.ndarray
    y1: np.ndarray
    f0: np.ndarray
    f1: np.ndarray
    quartic: np.ndarray | None = None

    interpolant: object = None

    def at(self, t):
        h = self.end - self.start
        u = (t - self.start) / h
        if not -1e-10 <= u <= 1 + 1e-10:
            raise ValueError("Outside dense interval")
        if self.interpolant is not None:
            return self.interpolant(t)
        value = (
            self.y0
            + (self.y1 - self.y0) * u * u * (3 - 2 * u)
            + h * u * (1 - u) * ((1 - u) * self.f0 - u * self.f1)
        )
        if self.quartic is not None:
            value = value + (u * u * (1 - u) * (1 - u)) * self.quartic
        return value

    def root(self, func):
        a, b = self.start, self.end
        fa, fb = func(a, self.y0), func(b, self.y1)
        if fa == 0:
            return a
        if fb == 0:
            return b
        if fa * fb > 0:
            return None
        for _ in range(48):
            m = (a + b) / 2
            if b - a < 1e-7:
                break
            if fa * func(m, self.at(m)) <= 0:
                b = m
            else:
                a = m
        return (a + b) / 2


def rk4(f, t, y, h):
    a = f(t, y)
    b = f(t + h / 2, y + h * a / 2)
    c = f(t + h / 2, y + h * b / 2)
    d = f(t + h, y + h * c)
    return y + h * (a + 2 * b + 2 * c + d) / 6


class Solver:
    def __init__(self, rtol=1e-8, step=30.0, fixed=False, atol=None, error_norm="max"):
        rtol = _validate_positive_number(rtol, "solver controls")
        step = _validate_positive_number(step, "solver controls", upper=3600.0)
        if rtol >= 1.0:
            raise ValueError("Invalid solver controls")
        if error_norm not in ("max", "rms"):
            raise ValueError("error_norm must be 'max' or 'rms'")
        self.rtol = rtol
        self.atol = _normalize_atol(atol)
        self.error_norm = error_norm
        self.fixed = bool(fixed)
        self.step = self.h = step
        self.stats = dict(
            accepted=0,
            rejected=0,
            evaluations=0,
            min_step=None,
            max_step=0.0,
            error_control="mixed_atol_rtol" if self.atol is not None else "legacy_scalar",
            error_norm=self.error_norm,
            dense_output="rk4_hermite3" if self.fixed else "dopri5_quartic4",
        )

    def _error_scale(self, y, end):
        peak = np.maximum(np.abs(y), np.abs(end))
        if self.atol is None:
            return self.rtol * (1.0 + peak)
        if isinstance(self.atol, np.ndarray) and self.atol.shape != y.shape:
            raise ValueError("atol length does not match state vector")
        return self.atol + self.rtol * peak

    def advance(self, f, t, y, stop):
        y = np.asarray(y, dtype=float)
        for _ in range(40):
            h = min(self.h, stop - t)
            if h <= 0 or t + h == t:
                raise ValueError("Step underflow")
            quartic = None
            if self.fixed:
                end = rk4(f, t, y, h)
                first, last = f(t, y), f(t + h, end)
                self.stats["evaluations"] += 6
            else:
                k = []
                for row in A:
                    end = y + h * sum((x * ki for x, ki in zip(row, k)), start=0.0)
                    k.append(f(t + sum(row) * h, end))
                first, last = k[0], k[-1]
                self.stats["evaluations"] += 7
                err = h * sum((a - b) * ki for a, b, ki in zip((*A[-1], 0), B, k))
                scaled = np.abs(err) / self._error_scale(y, end)
                ratio = (
                    float(np.max(scaled))
                    if self.error_norm == "max"
                    else float(math.sqrt(float(np.mean(scaled * scaled))))
                )
                if not np.isfinite(ratio):
                    raise ValueError("Nonfinite error")
                self.h = min(
                    self.step,
                    h * min(5.0, max(0.15, 0.9 * max(ratio, 1e-12) ** (-0.2))),
                )
                if ratio > 1:
                    self.stats["rejected"] += 1
                    continue
                quartic = h * sum(
                    (di * ki for di, ki in zip(D, k) if di), start=0.0
                )
            if not np.isfinite(end).all():
                raise ValueError("Nonfinite integration")
            self.stats["accepted"] += 1
            self.stats["min_step"] = min(h, self.stats["min_step"] or h)
            self.stats["max_step"] = max(h, self.stats["max_step"])
            return Segment(t, t + h, y, end, first, last, quartic)
        raise ValueError("Tolerance could not be achieved")


class HighOrderSolver(Solver):
    """Restart at every accepted step because the mission can reset states or controls."""

    def __init__(self, rtol, step, atol):
        super().__init__(rtol, step, atol=atol, error_norm="rms")
        try:
            from scipy.integrate import DOP853
        except ImportError:
            raise ValueError("DOP853 requires the analysis extra (SciPy)") from None
        self.method = DOP853
        self.stats.update(dense_output="dop853_order7", error_norm="dop853_blended")

    def advance(self, f, t, y, stop):
        calls = 0

        def bounded(at, state):
            nonlocal calls
            calls += 1
            if calls > 500:
                raise ValueError("DOP853 evaluation budget exceeded")
            return f(at, state)

        if stop <= t:
            raise ValueError("Step underflow")
        solver = self.method(bounded, t, y, stop, max_step=self.step,
                             first_step=min(self.h, stop-t), rtol=self.rtol, atol=self.atol)
        solver.step()
        if solver.status == "failed" or not np.isfinite(solver.y).all():
            raise ValueError("DOP853 step failed")
        self.stats["rejected"] += (calls - 1) // solver.n_stages - 1
        dense = solver.dense_output()
        h = solver.t - t
        self.h = min(self.step, solver.h_abs)
        self.stats["accepted"] += 1
        self.stats["evaluations"] += calls
        self.stats["min_step"] = min(h, self.stats["min_step"] or h)
        self.stats["max_step"] = max(h, self.stats["max_step"])
        return Segment(t, solver.t, y, solver.y, solver.K[0], solver.f, interpolant=dense)


def configured_solver(c, atol):
    if c.solver == "dop853":
        return HighOrderSolver(c.tolerance, c.max_step(), atol)
    return Solver(c.tolerance, c.max_step(), c.solver == "rk4", atol=atol)
