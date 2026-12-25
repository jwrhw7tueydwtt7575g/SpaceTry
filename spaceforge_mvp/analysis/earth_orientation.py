"""Earth orientation (IAU 1976 precession + ERA + EOP) and WGS-84 geodesy.

Equations follow:
- IERS Conventions (2010), Technical Note No. 36 (ERA Eq. 5.15, TIO locator s').
- Lieske et al. (1977), IAU 1976 precession angles (zeta_A, z_A, theta_A).
- NIMA TR8350.2, WGS-84 ellipsoid (a = 6378137.0 m, 1/f = 298.257223563).

Explicit limitation:
The default approximation omits the full IAU 2006/2000A nutation series (1,365+ terms).
It is therefore NOT a replacement for SOFA/ERFA or Orekit when sub-arcsecond
celestial pole offsets are required. Operators can supply dUT1, xp and yp via
``EopTable``; using ``EopTable.idealized_zero()`` omits polar motion and
UT1-UTC (up to ~0.9 s -> ~420 m equatorial drift).

Decision support only. Not flight certification.
"""

from __future__ import annotations

import csv
import io
import math
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Iterable, Tuple

import numpy as np

from .frames import LEAPS, UTC_PROVISIONAL_FROM, utc

ARCSEC_TO_RAD = math.pi / (180.0 * 3600.0)
MJD_J2000 = 51544.5
JD_UNIX_EPOCH = 2440587.5
MJD_UNIX_EPOCH = 40587.0
OMEGA_EARTH_RAD_S = 7.292115146706979e-5  # IERS nominal mean angular velocity (rad/s)

# WGS-84 defining constants (NIMA TR8350.2)
WGS84_A_M = 6378137.0
WGS84_INV_F = 298.257223563
WGS84_F = 1.0 / WGS84_INV_F
WGS84_E2 = WGS84_F * (2.0 - WGS84_F)
WGS84_B_M = WGS84_A_M * (1.0 - WGS84_F)

MODEL_ID = "IAU76_precession_ERA_EOP_v1_no_nutation"


def _finite_float(value: object, name: str, lo: float, hi: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite number")
    out = float(value)
    if not math.isfinite(out) or not lo <= out <= hi:
        raise ValueError(f"{name} must be in [{lo}, {hi}]")
    return out


def _rot_x(a: float) -> np.ndarray:
    c, s = math.cos(a), math.sin(a)
    return np.array([[1.0, 0.0, 0.0], [0.0, c, s], [0.0, -s, c]], dtype=float)


def _rot_y(a: float) -> np.ndarray:
    c, s = math.cos(a), math.sin(a)
    return np.array([[c, 0.0, -s], [0.0, 1.0, 0.0], [s, 0.0, c]], dtype=float)


def _rot_z(a: float) -> np.ndarray:
    c, s = math.cos(a), math.sin(a)
    return np.array([[c, s, 0.0], [-s, c, 0.0], [0.0, 0.0, 1.0]], dtype=float)


def _vec3(value: object, name: str) -> np.ndarray:
    arr = np.asarray(value, dtype=float)
    if arr.shape != (3,) or not np.isfinite(arr).all():
        raise ValueError(f"{name} must be a finite 3-vector")
    return arr.copy()


def _leap_offset_s(dt: datetime) -> int:
    return next(n for d, n in reversed(LEAPS) if d <= dt)


def is_leap_provisional(utc_str: str) -> bool:
    """Return True when epoch falls beyond the incorporated Bulletin C coverage."""
    return utc(utc_str) >= UTC_PROVISIONAL_FROM


def mjd_utc(utc_str: str) -> float:
    """Modified Julian Date (UTC) from an ISO UTC timestamp ending in Z."""
    dt = utc(utc_str)
    return MJD_UNIX_EPOCH + dt.timestamp() / 86400.0


def jd_from_mjd(mjd: float) -> float:
    return float(mjd) + 2400000.5


def julian_centuries_tt(utc_str: str) -> float:
    """TT Julian centuries elapsed since J2000.0."""
    dt = utc(utc_str)
    delta_tai = _leap_offset_s(dt)
    tt_seconds = dt.timestamp() + delta_tai + 32.184
    mjd_tt = MJD_UNIX_EPOCH + tt_seconds / 86400.0
    return (mjd_tt - MJD_J2000) / 36525.0


def earth_rotation_angle(jd_ut1: float) -> float:
    """IERS Conventions (2010) Eq. 5.15 Earth Rotation Angle in [0, 2*pi)."""
    if isinstance(jd_ut1, bool) or not isinstance(jd_ut1, (int, float)) or not math.isfinite(jd_ut1):
        raise ValueError("jd_ut1 must be finite")
    tu = float(jd_ut1) - 2451545.0
    revs = (0.7790572732640 + 1.00273781191135448 * tu) % 1.0
    return revs * math.tau


def tio_locator_s_prime(t_tt_centuries: float) -> float:
    """IERS Conventions (2010) secular TIO locator s' (rad)."""
    if isinstance(t_tt_centuries, bool) or not isinstance(t_tt_centuries, (int, float)) or not math.isfinite(t_tt_centuries):
        raise ValueError("t_tt_centuries must be finite")
    return -0.000047 * float(t_tt_centuries) * ARCSEC_TO_RAD


def iau1976_precession_matrix(t_tt_centuries: float) -> np.ndarray:
    """Lieske (1977) IAU 1976 precession matrix transforming J2000 -> mean of date."""
    if isinstance(t_tt_centuries, bool) or not isinstance(t_tt_centuries, (int, float)) or not math.isfinite(t_tt_centuries):
        raise ValueError("t_tt_centuries must be finite")
    t = float(t_tt_centuries)
    t2 = t * t
    t3 = t2 * t
    zeta = (2306.2181 * t + 0.30188 * t2 + 0.017998 * t3) * ARCSEC_TO_RAD
    z = (2306.2181 * t + 1.09468 * t2 + 0.018203 * t3) * ARCSEC_TO_RAD
    theta = (2004.3109 * t - 0.42665 * t2 - 0.041833 * t3) * ARCSEC_TO_RAD
    return _rot_z(-z) @ _rot_y(theta) @ _rot_z(-zeta)


def polar_motion_matrix(xp_arcsec: float, yp_arcsec: float, t_tt_centuries: float = 0.0) -> np.ndarray:
    """IERS polar motion matrix W = R3(-s') R2(-xp) R1(-yp) transforming TIRS -> ITRS."""
    xp = _finite_float(xp_arcsec, "xp_arcsec", -10.0, 10.0) * ARCSEC_TO_RAD
    yp = _finite_float(yp_arcsec, "yp_arcsec", -10.0, 10.0) * ARCSEC_TO_RAD
    s_prime = tio_locator_s_prime(t_tt_centuries)
    return _rot_z(-s_prime) @ _rot_y(-xp) @ _rot_x(-yp)


@dataclass(frozen=True)
class EopRecord:
    """Earth Orientation Parameters at one UTC Modified Julian Date."""

    mjd_utc: float
    xp_arcsec: float
    yp_arcsec: float
    dut1_s: float
    lod_s: float = 0.0

    def __post_init__(self) -> None:
        _finite_float(self.mjd_utc, "mjd_utc", 41317.0, 88069.0)  # 1972-2100
        _finite_float(self.xp_arcsec, "xp_arcsec", -10.0, 10.0)
        _finite_float(self.yp_arcsec, "yp_arcsec", -10.0, 10.0)
        _finite_float(self.dut1_s, "dut1_s", -1.5, 1.5)
        _finite_float(self.lod_s, "lod_s", -0.05, 0.05)


class EopTable:
    """Bounded piecewise-linear EOP table (no silent extrapolation when strict=True)."""

    def __init__(self, records: Iterable[EopRecord], strict: bool = True, idealized: bool = False):
        rows = sorted(records, key=lambda r: r.mjd_utc)
        if not rows or len(rows) > 10000:
            raise ValueError("EOP table needs 1–10000 records")
        if any(b.mjd_utc <= a.mjd_utc for a, b in zip(rows, rows[1:])):
            raise ValueError("EOP MJD entries must strictly increase")
        self.records: Tuple[EopRecord, ...] = tuple(rows)
        self.mjds = np.array([r.mjd_utc for r in rows], dtype=float)
        self.strict = bool(strict)
        self.idealized = bool(idealized)

    @classmethod
    def idealized_zero(cls) -> "EopTable":
        """Explicitly idealized zero polar motion / dUT1 table (not IERS observations)."""
        return cls(
            [EopRecord(41317.0, 0.0, 0.0, 0.0, 0.0), EopRecord(88069.0, 0.0, 0.0, 0.0, 0.0)],
            strict=True,
            idealized=True,
        )

    @classmethod
    def from_csv(cls, text: str, strict: bool = True) -> "EopTable":
        """Parse bounded CSV with columns: mjd_utc,xp_arcsec,yp_arcsec,dut1_s[,lod_s]."""
        if not isinstance(text, str) or len(text) > 1048576:
            raise ValueError("EOP CSV exceeds 1 MiB or is not text")
        reader = csv.DictReader(io.StringIO(text))
        required = {"mjd_utc", "xp_arcsec", "yp_arcsec", "dut1_s"}
        if not reader.fieldnames or not required.issubset(reader.fieldnames):
            raise ValueError("EOP CSV missing required columns")
        rows = []
        for idx, row in enumerate(reader):
            if idx >= 10000:
                raise ValueError("EOP CSV exceeds 10000 rows")
            rows.append(
                EopRecord(
                    mjd_utc=float(row["mjd_utc"]),
                    xp_arcsec=float(row["xp_arcsec"]),
                    yp_arcsec=float(row["yp_arcsec"]),
                    dut1_s=float(row["dut1_s"]),
                    lod_s=float(row.get("lod_s") or 0.0),
                )
            )
        return cls(rows, strict=strict, idealized=False)

    @classmethod
    def from_finals(cls, text: str) -> "EopTable":
        """Read a contiguous daily finals2000A excerpt, measured A fields only."""
        if not isinstance(text, str) or len(text) > 2000000 or not text.isascii():
            raise ValueError("Invalid finals2000A excerpt")
        rows = []
        for line in text.splitlines():
            if len(line) < 86 or line[16] != "I" or line[57] != "I":
                raise ValueError("Require observed pole, UT1 and LOD fields")
            day = float(line[7:15])
            if not day.is_integer() or (rows and day != rows[-1].mjd_utc + 1):
                raise ValueError("Expected consecutive MJD days")
            rows.append(EopRecord(day, float(line[18:27]), float(line[37:46]),
                                  float(line[58:68]), float(line[79:86])/1000))
        return cls(rows)

    def at(self, mjd: float) -> EopRecord:
        mjd = _finite_float(mjd, "mjd", 41317.0, 88069.0)
        if mjd < self.mjds[0] or mjd > self.mjds[-1]:
            if self.strict:
                raise ValueError("UTC epoch outside EOP table coverage")
            idx = 0 if mjd < self.mjds[0] else len(self.records) - 1
            r = self.records[idx]
            return EopRecord(mjd, r.xp_arcsec, r.yp_arcsec, r.dut1_s, r.lod_s)
        if len(self.records) == 1:
            r = self.records[0]
            return EopRecord(mjd, r.xp_arcsec, r.yp_arcsec, r.dut1_s, r.lod_s)
        i = int(np.searchsorted(self.mjds, mjd, side="right") - 1)
        i = max(0, min(len(self.records) - 2, i))
        a, b = self.records[i], self.records[i + 1]
        u = (mjd - a.mjd_utc) / (b.mjd_utc - a.mjd_utc)
        # Interpolate the continuous part only, apply a UTC step at midnight.
        delta = b.dut1_s - a.dut1_s
        if b.mjd_utc == a.mjd_utc + 1 and abs(delta) > .5:
            midnight = datetime.fromtimestamp((b.mjd_utc-MJD_UNIX_EPOCH)*86400, timezone.utc)
            if midnight not in dict(LEAPS) or abs(delta-1) > .05:
                raise ValueError("Unconfirmed DUT1 discontinuity")
            if u < 1:
                delta -= 1
        return EopRecord(
            mjd_utc=mjd,
            xp_arcsec=a.xp_arcsec + u * (b.xp_arcsec - a.xp_arcsec),
            yp_arcsec=a.yp_arcsec + u * (b.yp_arcsec - a.yp_arcsec),
            dut1_s=a.dut1_s + u * delta,
            lod_s=a.lod_s + u * (b.lod_s - a.lod_s),
        )


def icrf_to_itrs_matrix(utc_str: str, eop: EopTable | None = None, *, model: str = "legacy") -> np.ndarray:
    """Rotation matrix transforming GCRS/J2000 inertial vectors to ITRS (Earth-fixed).

    Combines IAU 1976 precession, IERS 2010 Earth Rotation Angle (using dUT1),
    and polar motion W(xp, yp, s'). Omits IAU 2006/2000A nutation terms.
    """
    table = eop if eop is not None else EopTable.idealized_zero()
    mjd = mjd_utc(utc_str)
    rec = table.at(mjd)
    if model == "iau2006":
        if table.idealized or not table.strict:
            raise ValueError("IAU 2006 requires explicit EOP coverage")
        try:
            import erfa
        except ImportError:
            raise ValueError("Install pyerfa for IAU 2006") from None
        dt = utc(utc_str)
        day = math.floor(mjd)
        seconds = (dt - dt.replace(hour=0,minute=0,second=0,microsecond=0)).total_seconds()
        return erfa.c2t06a(2400000.5 + day, (seconds + _leap_offset_s(dt) + 32.184)/86400,
                          2400000.5 + day, (seconds + rec.dut1_s)/86400,
                          rec.xp_arcsec*ARCSEC_TO_RAD, rec.yp_arcsec*ARCSEC_TO_RAD)
    if model != "legacy":
        raise ValueError("Unknown Earth orientation model")
    t_tt = julian_centuries_tt(utc_str)
    jd_ut1 = jd_from_mjd(mjd) + rec.dut1_s / 86400.0
    era = earth_rotation_angle(jd_ut1)
    p = iau1976_precession_matrix(t_tt)
    r_era = _rot_z(era)
    w = polar_motion_matrix(rec.xp_arcsec, rec.yp_arcsec, t_tt)
    return w @ r_era @ p


def icrf_to_itrs(
    r_icrf: object,
    v_icrf: object,
    utc_str: str,
    eop: EopTable | None = None,
    *, model: str = "legacy",
) -> Tuple[np.ndarray, np.ndarray]:
    """Transform inertial state (m, m/s) to Earth-fixed ITRS accounting for spin and LOD."""
    r = _vec3(r_icrf, "r_icrf")
    v = _vec3(v_icrf, "v_icrf")
    table = eop if eop is not None else EopTable.idealized_zero()
    rec = table.at(mjd_utc(utc_str))
    rot = icrf_to_itrs_matrix(utc_str, table, model=model)
    omega_val = OMEGA_EARTH_RAD_S * (1.0 - rec.lod_s / 86400.0)
    omega = np.array([0.0, 0.0, omega_val], dtype=float)
    r_itrs = rot @ r
    v_itrs = rot @ v - np.cross(omega, r_itrs)
    return r_itrs, v_itrs


def itrs_to_icrf(
    r_itrs: object,
    v_itrs: object,
    utc_str: str,
    eop: EopTable | None = None,
    *, model: str = "legacy",
) -> Tuple[np.ndarray, np.ndarray]:
    """Inverse of ``icrf_to_itrs``."""
    r = _vec3(r_itrs, "r_itrs")
    v = _vec3(v_itrs, "v_itrs")
    table = eop if eop is not None else EopTable.idealized_zero()
    rec = table.at(mjd_utc(utc_str))
    rot = icrf_to_itrs_matrix(utc_str, table, model=model)
    omega_val = OMEGA_EARTH_RAD_S * (1.0 - rec.lod_s / 86400.0)
    omega = np.array([0.0, 0.0, omega_val], dtype=float)
    r_icrf = rot.T @ r
    v_icrf = rot.T @ (v + np.cross(omega, r))
    return r_icrf, v_icrf


def geodetic_to_ecef(
    lat_deg: float, lon_deg: float, height_m: float = 0.0
) -> np.ndarray:
    """Convert WGS-84 geodetic (deg, deg, m) to ECEF Cartesian coordinates (m)."""
    lat = math.radians(_finite_float(lat_deg, "lat_deg", -90.0, 90.0))
    lon = math.radians(_finite_float(lon_deg, "lon_deg", -180.0, 180.0))
    h = _finite_float(height_m, "height_m", -1e5, 1e8)
    sl, cl = math.sin(lat), math.cos(lat)
    n = WGS84_A_M / math.sqrt(1.0 - WGS84_E2 * sl * sl)
    return np.array(
        [
            (n + h) * cl * math.cos(lon),
            (n + h) * cl * math.sin(lon),
            (n * (1.0 - WGS84_E2) + h) * sl,
        ],
        dtype=float,
    )


def ecef_to_geodetic(r_ecef: object) -> Tuple[float, float, float]:
    """Convert ECEF Cartesian (m) to WGS-84 geodetic (lat_deg, lon_deg, height_m)."""
    r = _vec3(r_ecef, "r_ecef")
    x, y, z = float(r[0]), float(r[1]), float(r[2])
    p = math.hypot(x, y)
    lon = math.atan2(y, x)
    if p < 1e-12:
        lat = math.copysign(math.pi / 2.0, z)
        return math.degrees(lat), math.degrees(lon), abs(z) - WGS84_B_M
    # Iterative fixed-point convergence (sub-nanometer in <= 8 iterations).
    lat = math.atan2(z, p * (1.0 - WGS84_E2))
    h = 0.0
    for _ in range(12):
        sl = math.sin(lat)
        n = WGS84_A_M / math.sqrt(1.0 - WGS84_E2 * sl * sl)
        h = p / max(math.cos(lat), 1e-15) - n
        next_lat = math.atan2(z, p * (1.0 - WGS84_E2 * n / (n + h)))
        if abs(next_lat - lat) < 1e-14:
            lat = next_lat
            break
        lat = next_lat
    sl = math.sin(lat)
    n = WGS84_A_M / math.sqrt(1.0 - WGS84_E2 * sl * sl)
    h = p / math.cos(lat) - n if abs(math.cos(lat)) > 1e-6 else abs(z) / max(abs(sl), 1e-15) - n * (1.0 - WGS84_E2)
    return math.degrees(lat), math.degrees(lon), h


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
