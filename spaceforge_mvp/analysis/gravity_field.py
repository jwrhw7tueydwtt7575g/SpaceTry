"""Singularity-free Pines (1973) spherical-harmonic gravity model (pure NumPy).

Implements Samuel Pines, "Uniform Representation of the Gravitational Potential
and its Derivatives", AIAA Journal 11(11):1508-1511, 1973
(https://doi.org/10.2514/3.50619).

Evaluates full zonal + tesseral + sectoral gravity fields in a body-fixed frame
with zero polar singularity (safe directly at x = y = 0). Supports restricted
static ICGEM GFC input (bounded degree <= 20, <= 256 KiB, ASCII, never opens
client file paths).

Limitations:
- Static field only (no solid Earth/ocean tides, pole tide, or relativity).
- Caller must supply body-fixed position r_ecef (see earth_orientation.icrf_to_itrs).
- Existing SpaceForge default simulations remain zonal-only (forces.gravity).

Decision support only. Not flight certification.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Tuple

import numpy as np

MAX_DEGREE = 20
MAX_GFC_BYTES = 262144


def _norm_factor(n: int, m: int) -> float:
    """Factor converting fully-normalized (Cbar, Sbar) -> unnormalized (C, S)."""
    k = 1.0 if m == 0 else 2.0
    log_val = 0.5 * (
        math.log(k * (2 * n + 1))
        + math.lgamma(n - m + 1)
        - math.lgamma(n + m + 1)
    )
    return math.exp(log_val)


@dataclass(frozen=True)
class SphericalHarmonicField:
    """Bounded static spherical-harmonic gravity field (fully normalized inputs)."""

    mu: float
    reference_radius: float
    degree: int
    c_bar: np.ndarray
    s_bar: np.ndarray
    source: str = "spherical_harmonics"

    def __post_init__(self) -> None:
        if isinstance(self.mu, bool) or not isinstance(self.mu, (int, float)) or not math.isfinite(self.mu) or self.mu <= 0:
            raise ValueError("mu must be positive and finite")
        if (
            isinstance(self.reference_radius, bool)
            or not isinstance(self.reference_radius, (int, float))
            or not math.isfinite(self.reference_radius)
            or self.reference_radius <= 0
        ):
            raise ValueError("reference_radius must be positive and finite")
        if type(self.degree) is not int or not 0 <= self.degree <= MAX_DEGREE:
            raise ValueError(f"degree must be an integer in [0, {MAX_DEGREE}]")
        n = self.degree + 1
        c = np.asarray(self.c_bar, dtype=float)
        s = np.asarray(self.s_bar, dtype=float)
        if c.shape != (n, n) or s.shape != (n, n) or not np.isfinite(c).all() or not np.isfinite(s).all():
            raise ValueError("c_bar and s_bar must be finite (degree+1, degree+1) arrays")
        if abs(c[0, 0] - 1.0) > 1e-12 or abs(s[0, 0]) > 1e-12:
            raise ValueError("Monopole coefficient c_bar[0,0] must be 1 and s_bar[0,0] must be 0")
        c.setflags(write=False)
        s.setflags(write=False)
        object.__setattr__(self, "c_bar", c)
        object.__setattr__(self, "s_bar", s)

    @classmethod
    def from_zonals(
        cls, mu: float, reference_radius: float, zonals_j: Tuple[float, ...], source: str = "zonals"
    ) -> "SphericalHarmonicField":
        """Build a zonal-only field from unnormalized J2..Jn (matching constants.Body.zonals)."""
        deg = 0 if not zonals_j else len(zonals_j) + 1
        if deg > MAX_DEGREE:
            raise ValueError(f"Maximum supported degree is {MAX_DEGREE}")
        c = np.zeros((deg + 1, deg + 1), dtype=float)
        s = np.zeros((deg + 1, deg + 1), dtype=float)
        c[0, 0] = 1.0
        for n, jn in enumerate(zonals_j, 2):
            c[n, 0] = -float(jn) / math.sqrt(2 * n + 1)
        return cls(float(mu), float(reference_radius), deg, c, s, source=source)


def parse_icgem_full(text: str, max_degree: int = MAX_DEGREE) -> SphericalHarmonicField:
    """Parse static ICGEM GFC text into a bounded ``SphericalHarmonicField``."""
    if type(max_degree) is not int or not 2 <= max_degree <= MAX_DEGREE:
        raise ValueError(f"max_degree must be in [2, {MAX_DEGREE}]")
    if not isinstance(text, str) or len(text) > MAX_GFC_BYTES or not text.isascii():
        raise ValueError("Invalid GFC size/encoding")
    hdr: dict[str, str] = {}
    coeffs: dict[tuple[int, int], tuple[float, float]] = {}
    reading = False
    for line in text.splitlines():
        fields = line.split()
        if not fields:
            continue
        if len(line) > 512:
            raise ValueError("Long GFC record")
        if not reading:
            if fields == ["end_of_head"]:
                reading = True
            elif len(fields) >= 2:
                if fields[0] in hdr:
                    raise ValueError("Duplicate header")
                hdr[fields[0]] = fields[1]
            continue
        if fields[0] != "gfc" or len(fields) not in (5, 7, 9):
            raise ValueError("Expected static gfc")
        n, m = int(fields[1]), int(fields[2])
        vals = [float(x.replace("D", "E")) for x in fields[3:]]
        if (
            not 0 <= m <= n <= 360
            or not np.isfinite(vals).all()
            or (n, m) in coeffs
            or abs(vals[0]) > 1.01
            or abs(vals[1]) > 1.01
            or (m == 0 and vals[1] != 0.0)
        ):
            raise ValueError("Invalid coefficient")
        if n <= max_degree:
            coeffs[(n, m)] = (vals[0], vals[1])
    norm = hdr.get("norm")
    if norm not in ("fully_normalized", "unnormalized"):
        raise ValueError("Unsupported GFC normalization")
    radius = float(hdr.get("radius", "0"))
    mu = float(hdr.get("earth_gravity_constant", "0"))
    if not (math.isfinite(radius) and radius > 0 and math.isfinite(mu) and mu > 0):
        raise ValueError("Missing positive radius or earth_gravity_constant in GFC header")
    degree = max((n for n, _ in coeffs if n <= max_degree), default=0)
    if degree < 2:
        raise ValueError("GFC must supply coefficients up to at least degree 2")
    c_bar = np.zeros((degree + 1, degree + 1), dtype=float)
    s_bar = np.zeros((degree + 1, degree + 1), dtype=float)
    c_bar[0, 0] = 1.0
    for (n, m), (cval, sval) in coeffs.items():
        if n == 0 and m == 0:
            c_bar[0, 0] = cval
            s_bar[0, 0] = sval
            continue
        scale = 1.0 if norm == "fully_normalized" else 1.0 / _norm_factor(n, m)
        c_bar[n, m] = cval * scale
        s_bar[n, m] = sval * scale
    return SphericalHarmonicField(mu, radius, degree, c_bar, s_bar, source="user_gfc_full")


def pines_gravity(
    r_ecef: object, field: SphericalHarmonicField, degree: int | None = None
) -> Tuple[float, np.ndarray]:
    """Return body-fixed gravitational potential (m^2/s^2) and acceleration (m/s^2).

    Singularity-free everywhere outside the origin using Pines (1973) derived
    Helmholtz polynomials ``A_{n,m}(u)`` and Cartesian projections ``(s, t, u)``.
    """
    r_vec = np.asarray(r_ecef, dtype=float)
    if r_vec.shape != (3,) or not np.isfinite(r_vec).all():
        raise ValueError("r_ecef must be a finite 3-vector")
    deg = field.degree if degree is None else degree
    if type(deg) is not int or not 0 <= deg <= field.degree:
        raise ValueError(f"degree must be an integer in [0, {field.degree}]")
    r = float(np.linalg.norm(r_vec))
    if r == 0.0:
        raise ValueError("Gravity singularity at origin")
    s, t, u = float(r_vec[0] / r), float(r_vec[1] / r), float(r_vec[2] / r)
    re_over_r = field.reference_radius / r
    rho = field.mu / r

    # Unnormalized coefficients C, S (safe for degree <= 20; 40! ~ 8e47 << 1.8e308).
    n_max = deg
    a_poly = np.zeros((n_max + 2, n_max + 2), dtype=float)
    a_poly[0, 0] = 1.0
    for m in range(1, n_max + 2):
        a_poly[m, m] = (2 * m - 1) * a_poly[m - 1, m - 1]
    for m in range(0, n_max + 1):
        a_poly[m + 1, m] = (2 * m + 1) * u * a_poly[m, m]
    for n in range(2, n_max + 2):
        for m in range(0, n - 1):
            a_poly[n, m] = (
                (2 * n - 1) * u * a_poly[n - 1, m] - (n + m - 1) * a_poly[n - 2, m]
            ) / (n - m)

    rm = np.zeros(n_max + 1, dtype=float)
    im = np.zeros(n_max + 1, dtype=float)
    rm[0] = 1.0
    for m in range(1, n_max + 1):
        rm[m] = s * rm[m - 1] - t * im[m - 1]
        im[m] = s * im[m - 1] + t * rm[m - 1]

    potential = 0.0
    a1 = 0.0
    a2 = 0.0
    a3 = 0.0
    a4 = 0.0
    scale_n = 1.0
    for n in range(0, n_max + 1):
        rho_n = rho * scale_n / r
        pot_n = 0.0
        a1_n = 0.0
        a2_n = 0.0
        a3_n = 0.0
        a4_n = 0.0
        for m in range(0, n + 1):
            nf = _norm_factor(n, m)
            cnm = field.c_bar[n, m] * nf
            snm = field.s_bar[n, m] * nf
            d_nm = cnm * rm[m] + snm * im[m]
            anm = a_poly[n, m]
            pot_n += anm * d_nm
            a3_n += a_poly[n, m + 1] * d_nm
            a4_n += (n + m + 1) * anm * d_nm + u * a_poly[n, m + 1] * d_nm
            if m > 0:
                e_nm = cnm * rm[m - 1] + snm * im[m - 1]
                f_nm = snm * rm[m - 1] - cnm * im[m - 1]
                a1_n += m * anm * e_nm
                a2_n += m * anm * f_nm
        potential += rho * scale_n * pot_n
        a1 += rho_n * a1_n
        a2 += rho_n * a2_n
        a3 += rho_n * a3_n
        a4 += rho_n * a4_n
        scale_n *= re_over_r

    ax = a1 - s * a4
    ay = a2 - t * a4
    az = a3 - u * a4
    return potential, np.array([ax, ay, az], dtype=float)
