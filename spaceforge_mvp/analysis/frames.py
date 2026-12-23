"""Active rotations, scalar-first Hamilton quaternions and UTC time support."""

import re
from datetime import datetime, timedelta, timezone
from math import acos, atan2, cos, sin, sqrt, tau

import numpy as np

from .constants import GMST

DATES = "197201 197207 197301 197401 197501 197601 197701 197801 197901 198001 198107 198207 198307 198507 198801 199001 199101 199207 199307 199407 199601 199707 199901 200601 200901 201207 201507 201701"
# No leap second has been announced after 2017-01-01. The table above is the
# authoritative part; later dates use TAI-UTC = 37 s provisionally until IERS
# Bulletin C is incorporated. Propagate across a future insertion only after
# updating DATES and revalidating. This avoids rejecting every date after 2026.
UTC_END_YEAR = 2100
UTC_PROVISIONAL_FROM = datetime(2017, 1, 1, tzinfo=timezone.utc)


def leap_table(dates=DATES):
    values = [
        datetime.strptime(d, "%Y%m").replace(tzinfo=timezone.utc) for d in dates.split()
    ]
    if not values or values[0].year != 1972 or values != sorted(set(values)):
        raise ValueError("Invalid leap dates")
    return tuple(zip(values, range(10, 10 + len(values))))


LEAPS = leap_table()
J2000 = datetime(2000, 1, 1, 12, tzinfo=timezone.utc)


def utc(value):
    if not isinstance(value, str) or not re.fullmatch(
        r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?Z", value
    ):
        raise ValueError("Use UTC ending in Z")
    dt = datetime.fromisoformat(value)
    if dt.tzinfo != timezone.utc or not 1972 <= dt.year <= UTC_END_YEAR:
        raise ValueError(f"UTC coverage 1972–{UTC_END_YEAR} only")
    return dt


def time_scales(value):
    dt = utc(value)
    delta = next(n for d, n in reversed(LEAPS) if d <= dt)
    return {
        s: (dt + timedelta(seconds=x)).replace(tzinfo=None).isoformat()
        for s, x in [
            ("UTC", 0),
            ("TAI", delta),
            ("TT", delta + 32.184),
            ("GPS", delta - 19),
        ]
        if s != "GPS" or dt >= datetime(1980, 1, 6, tzinfo=timezone.utc)
    }


def gmst(days):
    return (GMST[0] + GMST[1] * days) % 24 * tau / 24


def rz(a):
    return np.array([[cos(a), -sin(a), 0], [sin(a), cos(a), 0], [0, 0, 1.0]])


def fixed(r, v, angle, spin, inverse=False):
    rot = rz(angle if inverse else -angle)
    x = rot @ r
    return x, rot @ v + (1 if inverse else -1) * np.cross([0, 0, spin], x)


def unit(x):
    n = np.linalg.norm(x)
    if not np.isfinite(n) or n < 1e-15:
        raise ValueError("Degenerate vector")
    return np.asarray(x) / n


def rtn(r, v):
    z = unit(np.cross(r, v))
    x = unit(r)
    return np.array([x, np.cross(z, x), z])


def multiply(a, b):
    w, x, y, z = a
    s, i, j, k = b
    return np.array(
        [
            w * s - x * i - y * j - z * k,
            w * i + x * s + y * k - z * j,
            w * j - x * k + y * s + z * i,
            w * k + x * j - y * i + z * s,
        ]
    )


def matrix(q):
    w, x, y, z = unit(q)
    return np.array(
        [
            [1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
            [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
            [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)],
        ]
    )


def cartesian(mu, a, e, i, node, arg, nu):
    if a <= 0 or not 0 <= e < 1:
        raise ValueError("Elliptic elements only")
    p = a * (1 - e * e)
    rot = (
        rz(node)
        @ np.array([[1, 0, 0], [0, cos(i), -sin(i)], [0, sin(i), cos(i)]])
        @ rz(arg)
    )
    return rot @ np.array([cos(nu), sin(nu), 0]) * p / (
        1 + e * cos(nu)
    ), rot @ np.array([-sin(nu), e + cos(nu), 0]) * sqrt(mu / p)


def elements(mu, r, v):
    h = np.cross(r, v)
    z = unit(h)
    ev = np.cross(v, h) / mu - unit(r)
    e = np.linalg.norm(ev)
    if e >= 1:
        raise ValueError("Elliptic elements only")
    n = np.cross([0, 0, 1], z)
    n = unit(n) if np.linalg.norm(n) > 1e-12 else np.array([1.0, 0, 0])
    peri = unit(ev) if e > 1e-12 else n

    def angle(x, y):
        return atan2(np.cross(x, y) @ z, x @ y)

    return (
        h @ h / (mu * (1 - e * e)),
        e,
        acos(np.clip(z[2], -1, 1)),
        atan2(n[1], n[0]),
        angle(n, peri),
        angle(peri, r),
    )
