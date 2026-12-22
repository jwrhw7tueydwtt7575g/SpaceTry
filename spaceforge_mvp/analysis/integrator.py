"""Dormand–Prince 5(4) or RK4 with cubic Hermite continuous extension."""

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


@dataclass
class Segment:
    start: float
    end: float
    y0: np.ndarray
    y1: np.ndarray
    f0: np.ndarray
    f1: np.ndarray

    def at(self, t):
        h = self.end - self.start
        u = (t - self.start) / h
        if not -1e-10 <= u <= 1 + 1e-10:
            raise ValueError("Outside dense interval")
        return (
            self.y0
            + (self.y1 - self.y0) * u * u * (3 - 2 * u)
            + h * u * (1 - u) * ((1 - u) * self.f0 - u * self.f1)
        )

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
    def __init__(self, rtol=1e-8, step=30.0, fixed=False):
        if not 0 < rtol < 1 or not 0 < step <= 3600:
            raise ValueError("Invalid solver controls")
        self.rtol = rtol
        self.fixed = fixed
        self.step = self.h = step
        self.stats = dict(
            accepted=0, rejected=0, evaluations=0, min_step=None, max_step=0.0
        )

    def advance(self, f, t, y, stop):
        for _ in range(40):
            h = min(self.h, stop - t)
            if h <= 0 or t + h == t:
                raise ValueError("Step underflow")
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
                ratio = np.max(
                    abs(err) / (self.rtol * (1 + np.maximum(abs(y), abs(end))))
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
            if not np.isfinite(end).all():
                raise ValueError("Nonfinite integration")
            self.stats["accepted"] += 1
            self.stats["min_step"] = min(h, self.stats["min_step"] or h)
            self.stats["max_step"] = max(h, self.stats["max_step"])
            return Segment(t, t + h, y, end, first, last)
        raise ValueError("Tolerance could not be achieved")
