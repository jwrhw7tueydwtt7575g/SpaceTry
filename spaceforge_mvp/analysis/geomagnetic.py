"""Schmidt semi-normalized spherical-harmonic geomagnetic field evaluator.

Supports operator-supplied IAGA SHC files (such as official IGRF-14 from
Beggan et al. / IAGA V-MOD, 2025, https://doi.org/10.1186/s40623-025-02360-0)
with linear secular-variation interpolation between epochs.

The bundled IGRF-14 table is checked against the NOAA coefficient release. Tests verify
the exact Schmidt semi-normalized scalar potential gradient (B = -grad V),
axial-dipole parity with ``forces.magnetic``, curl(B) = 0, and div(B) = 0.

Decision support only. Not flight certification.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from functools import lru_cache
from typing import Tuple

import numpy as np

MAX_DEGREE = 13
MAX_SHC_BYTES = 524288
DEFAULT_RE_M = 6371200.0  # IGRF reference spherical radius (m)


@dataclass(frozen=True)
class GeomagneticModel:
    """Bounded geomagnetic spherical-harmonic coefficient snapshots (nT)."""

    degree: int
    epochs: Tuple[float, ...]
    g_nt: np.ndarray  # (n_epochs, degree+1, degree+1)
    h_nt: np.ndarray  # (n_epochs, degree+1, degree+1)
    reference_radius_m: float = DEFAULT_RE_M
    source: str = "operator_shc"

    def __post_init__(self) -> None:
        if type(self.degree) is not int or not 1 <= self.degree <= MAX_DEGREE:
            raise ValueError(f"degree must be in [1, {MAX_DEGREE}]")
        if (
            isinstance(self.reference_radius_m, bool)
            or not isinstance(self.reference_radius_m, (int, float))
            or not math.isfinite(self.reference_radius_m)
            or self.reference_radius_m <= 0
        ):
            raise ValueError("reference_radius_m must be positive and finite")
        if not self.epochs or any(b <= a for a, b in zip(self.epochs, self.epochs[1:])):
            raise ValueError("epochs must be strictly increasing decimal years")
        g = np.asarray(self.g_nt, dtype=float)
        h = np.asarray(self.h_nt, dtype=float)
        expected = (len(self.epochs), self.degree + 1, self.degree + 1)
        if g.shape != expected or h.shape != expected or not np.isfinite(g).all() or not np.isfinite(h).all():
            raise ValueError("g_nt and h_nt must be finite (n_epochs, degree+1, degree+1) arrays")
        g.setflags(write=False)
        h.setflags(write=False)
        object.__setattr__(self, "g_nt", g)
        object.__setattr__(self, "h_nt", h)

    @classmethod
    def axial_dipole(cls, g10_nt: float = -29400.0, reference_radius_m: float = DEFAULT_RE_M) -> "GeomagneticModel":
        """Single axial-dipole model (real Earth IGRF uses negative g10 so equatorial Bz > 0).

        Note: ``forces.magnetic`` uses the opposite sign convention (matching ``g10_nt=+31200.0``
        at ``re = body.radius``). Kept distinct intentionally to avoid breaking legacy tests.
        """
        if isinstance(g10_nt, bool) or not isinstance(g10_nt, (int, float)) or not math.isfinite(g10_nt):
            raise ValueError("g10_nt must be finite")
        g = np.zeros((1, 2, 2), dtype=float)
        h = np.zeros((1, 2, 2), dtype=float)
        g[0, 1, 0] = float(g10_nt)
        return cls(1, (2025.0,), g, h, reference_radius_m=reference_radius_m, source="axial_dipole")

    def coeffs_at(self, decimal_year: float, strict: bool = True) -> Tuple[np.ndarray, np.ndarray]:
        if isinstance(decimal_year, bool) or not isinstance(decimal_year, (int, float)) or not math.isfinite(decimal_year):
            raise ValueError("decimal_year must be finite")
        yr = float(decimal_year)
        if len(self.epochs) == 1:
            if strict and abs(yr - self.epochs[0]) > 1e-6:
                raise ValueError("Single-epoch model requires exact epoch match")
            return self.g_nt[0], self.h_nt[0]
        if yr < self.epochs[0] or yr > self.epochs[-1]:
            if strict:
                raise ValueError("decimal_year outside geomagnetic model epoch coverage")
            idx = 0 if yr < self.epochs[0] else len(self.epochs) - 1
            return self.g_nt[idx], self.h_nt[idx]
        i = max(0, min(len(self.epochs) - 2, int(np.searchsorted(self.epochs, yr, side="right") - 1)))
        u = (yr - self.epochs[i]) / (self.epochs[i + 1] - self.epochs[i])
        return (
            self.g_nt[i] + u * (self.g_nt[i + 1] - self.g_nt[i]),
            self.h_nt[i] + u * (self.h_nt[i + 1] - self.h_nt[i]),
        )


def parse_igrf_shc(text: str) -> GeomagneticModel:
    """Parse an operator-supplied IAGA ``.shc`` coefficient file (ASCII, <= 512 KiB)."""
    if not isinstance(text, str) or len(text) > MAX_SHC_BYTES or not text.isascii():
        raise ValueError("Invalid SHC text or size")
    lines = [ln.strip() for ln in text.splitlines() if ln.strip() and not ln.strip().startswith("#")]
    if len(lines) < 3:
        raise ValueError("SHC file is incomplete")
    hdr = lines[0].split()
    if len(hdr) < 3:
        raise ValueError("Invalid SHC header")
    n_min, n_max, n_times = int(hdr[0]), int(hdr[1]), int(hdr[2])
    if n_min != 1 or not 1 <= n_max <= MAX_DEGREE or not 1 <= n_times <= 100:
        raise ValueError("Unsupported SHC degree or epoch count")
    epochs = tuple(float(x) for x in lines[1].split())
    if len(epochs) != n_times:
        raise ValueError("SHC epoch count mismatch")
    g = np.zeros((n_times, n_max + 1, n_max + 1), dtype=float)
    h = np.zeros((n_times, n_max + 1, n_max + 1), dtype=float)
    seen = set()
    for row in lines[2:]:
        parts = row.split()
        if len(parts) != 2 + n_times:
            raise ValueError("SHC row length mismatch")
        n, m_signed = int(parts[0]), int(parts[1])
        if (n, m_signed) in seen:
            raise ValueError("Duplicate SHC row")
        seen.add((n, m_signed))
        m = abs(m_signed)
        if not 1 <= n <= n_max or m > n:
            raise ValueError("SHC degree/order out of range")
        vals = [float(x) for x in parts[2:]]
        if not all(math.isfinite(x) for x in vals):
            raise ValueError("Nonfinite SHC coefficient")
        if m_signed >= 0:
            g[:, n, m] = vals
        else:
            h[:, n, m] = vals
    return GeomagneticModel(n_max, epochs, g, h, source="operator_shc")


def _schmidt_to_unnorm_factor(n: int, m: int) -> float:
    """Factor converting Schmidt semi-normalized (g, h) to unnormalized Legendre basis."""
    if m == 0:
        return 1.0
    return math.exp(0.5 * (math.log(2.0) + math.lgamma(n - m + 1) - math.lgamma(n + m + 1)))


def magnetic_potential_and_field_ecef(
    r_ecef_m: object,
    model: GeomagneticModel,
    decimal_year: float = 2025.0,
    strict_epoch: bool = True,
) -> Tuple[float, np.ndarray]:
    """Evaluate geomagnetic scalar potential ``V`` (T m) and field ``B = -grad(V)`` (T).

    Uses Pines-style Cartesian Helmholtz recursion so the poles ``x = y = 0`` are
    completely singularity-free.
    """
    r_vec = np.asarray(r_ecef_m, dtype=float)
    if r_vec.shape != (3,) or not np.isfinite(r_vec).all():
        raise ValueError("r_ecef_m must be a finite 3-vector")
    r = float(np.linalg.norm(r_vec))
    if r <= 0.0:
        raise ValueError("Geomagnetic singularity at origin")
    g_nt, h_nt = model.coeffs_at(decimal_year, strict=strict_epoch)
    s, t, u = float(r_vec[0] / r), float(r_vec[1] / r), float(r_vec[2] / r)
    n_max = model.degree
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

    re = model.reference_radius_m
    re_over_r = re / r
    scale_n = re_over_r * re_over_r  # starts at (a/r)^2 for n=1
    potential = 0.0
    a1 = a2 = a3 = a4 = 0.0
    for n in range(1, n_max + 1):
        # V = a * sum (a/r)^(n+1) * sum (g cos m*lam + h sin m*lam) P_n^m
        pot_n = 0.0
        a1_n = a2_n = a3_n = a4_n = 0.0
        for m in range(0, n + 1):
            sf = _schmidt_to_unnorm_factor(n, m)
            gnm = g_nt[n, m] * 1e-9 * sf  # nT -> T
            hnm = h_nt[n, m] * 1e-9 * sf
            d_nm = gnm * rm[m] + hnm * im[m]
            anm = a_poly[n, m]
            pot_n += anm * d_nm
            a3_n += a_poly[n, m + 1] * d_nm
            a4_n += (n + m + 1) * anm * d_nm + u * a_poly[n, m + 1] * d_nm
            if m > 0:
                e_nm = gnm * rm[m - 1] + hnm * im[m - 1]
                f_nm = hnm * rm[m - 1] - gnm * im[m - 1]
                a1_n += m * anm * e_nm
                a2_n += m * anm * f_nm
        fac = re * scale_n
        potential += fac * pot_n
        grad_fac = fac / r
        a1 += grad_fac * a1_n
        a2 += grad_fac * a2_n
        a3 += grad_fac * a3_n
        a4 += grad_fac * a4_n
        scale_n *= re_over_r

    # grad(V) = (a1 - s*a4, a2 - t*a4, a3 - u*a4); geomagnetic field B = -grad(V)
    b_vec = -np.array([a1 - s * a4, a2 - t * a4, a3 - u * a4], dtype=float)
    return potential, b_vec


@lru_cache(maxsize=1)
def igrf14():
    """IAGA V-MOD IGRF-14, including linear secular variation through 2030."""
    import hashlib
    from pathlib import Path

    raw = Path(__file__).with_name("IGRF14.shc").read_bytes()
    if hashlib.sha256(raw).hexdigest() != "717f6dce821a8f2bfcc6a77f79cc227ba91f61aeb458d5433e8c72450d48f8e0":
        raise ValueError("IGRF-14 coefficient digest mismatch")
    return parse_igrf_shc(raw.decode("ascii"))
