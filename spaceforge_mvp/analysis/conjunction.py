"""Short-term encounter B-plane projection and 2D collision probability (Pc).

Implements the standard linear-encounter Gaussian projection into the B-plane
and exact 1D-reduced 2D integral over a circular hard-body disk (Alfano 2005,
JAS 53(1):103-109, https://doi.org/10.1007/BF03546397) plus the covariance
scaling dilution bound (Pc_max).

Explicit limitations:
- Short-term linear relative motion (constant relative velocity across encounter).
- Spherical combined hard-body radius (HBR = R1 + R2).
- Uncorrelated zero-mean Gaussian position errors with positive-definite covariance.
- No operational conjunction-screening or maneuvers-decision claim; follow NASA
  CARA guidance and covariance-realism validation before operational decisions.

Decision support only. Not flight certification.
"""

from __future__ import annotations

import math
from typing import Any, Dict

import numpy as np

NOTICE = "Decision support only. Not flight certification or operational conjunction screening."
ASSUMPTIONS = [
    "Linear relative motion over the encounter interval (constant relative velocity).",
    "Spherical combined hard-body disk centered in the 2D encounter B-plane.",
    "Gaussian position uncertainty with symmetric positive-definite combined covariance.",
    "No covariance-realism verification, drag/solar-flux non-Gaussianity or curvilinear orbit effects.",
]

# Precompute 64-node Gauss-Legendre nodes/weights on [-1, 1] once.
_GL_NODES, _GL_WEIGHTS = np.polynomial.legendre.leggauss(64)


def _pos_float(value: Any, name: str, allow_zero: bool = False) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite number")
    out = float(value)
    if not math.isfinite(out) or (out < 0.0 if allow_zero else out <= 0.0):
        raise ValueError(f"{name} must be finite and {'nonnegative' if allow_zero else 'positive'}")
    return out


def _vec3(value: Any, name: str) -> np.ndarray:
    arr = np.asarray(value, dtype=float)
    if arr.shape != (3,) or not np.isfinite(arr).all():
        raise ValueError(f"{name} must be a finite 3-vector")
    return arr.copy()


def _sym_pd(cov: Any, n: int, name: str) -> np.ndarray:
    arr = np.asarray(cov, dtype=float)
    if arr.shape != (n, n) or not np.isfinite(arr).all():
        raise ValueError(f"{name} must be a finite ({n}, {n}) matrix")
    if not np.allclose(arr, arr.T, rtol=1e-8, atol=1e-12):
        raise ValueError(f"{name} must be symmetric")
    sym = 0.5 * (arr + arr.T)
    eigvals = np.linalg.eigvalsh(sym)
    if float(eigvals[0]) <= 0.0:
        raise ValueError(f"{name} must be strictly positive definite")
    return sym


def b_plane_projection(
    r_rel_m: Any, v_rel_mps: Any, cov_combined_m2: Any
) -> Dict[str, Any]:
    """Project relative miss vector and 3x3 covariance onto the 2D encounter B-plane."""
    r = _vec3(r_rel_m, "r_rel_m")
    v = _vec3(v_rel_mps, "v_rel_mps")
    cov = _sym_pd(cov_combined_m2, 3, "cov_combined_m2")
    vn = float(np.linalg.norm(v))
    if vn < 1e-6:
        raise ValueError("Relative velocity is too small to define a B-plane")
    eta = v / vn
    cross = np.cross(r, v)
    cn = float(np.linalg.norm(cross))
    if cn > 1e-9:
        zeta = cross / cn
    else:
        # Exact zero miss distance: choose an arbitrary orthogonal axis deterministically.
        ref = np.array([1.0, 0.0, 0.0]) if abs(eta[0]) < 0.9 else np.array([0.0, 1.0, 0.0])
        zeta = np.cross(eta, ref)
        zeta /= np.linalg.norm(zeta)
    xi = np.cross(eta, zeta)
    xi /= np.linalg.norm(xi)
    basis_2d = np.vstack([xi, zeta])  # rows span B-plane
    miss_2d = basis_2d @ r
    cov_2d = 0.5 * (basis_2d @ cov @ basis_2d.T + (basis_2d @ cov @ basis_2d.T).T)
    eigvals, eigvecs = np.linalg.eigh(cov_2d)
    if float(eigvals[0]) <= 0.0:
        raise ValueError("Projected 2D B-plane covariance is not positive definite")
    miss_principal = eigvecs.T @ miss_2d
    sigma_x = math.sqrt(float(eigvals[0]))  # minor
    sigma_y = math.sqrt(float(eigvals[1]))  # major
    mahal = math.sqrt(
        float((miss_principal[0] / sigma_x) ** 2 + (miss_principal[1] / sigma_y) ** 2)
    )
    return dict(
        xi=xi.tolist(),
        eta=eta.tolist(),
        zeta=zeta.tolist(),
        miss_2d_m=miss_2d.tolist(),
        miss_principal_m=miss_principal.tolist(),
        cov_2d_m2=cov_2d.tolist(),
        sigma_minor_m=sigma_x,
        sigma_major_m=sigma_y,
        aspect_ratio=sigma_y / sigma_x,
        mahalanobis=mahal,
    )


def alfano_pc_2d(
    x_m: float,
    y_m: float,
    sigma_x_m: float,
    sigma_y_m: float,
    hbr_m: float,
    panels: int = 8,
) -> float:
    """Exact 2D Gaussian probability inside a disk of radius ``hbr_m``.

    Integrates over ``y in [-hbr, +hbr]`` using analytic ``erf`` in ``x`` and
    composite 64-point Gauss-Legendre quadrature (accurate across high aspect ratios).
    """
    xm = float(x_m)
    ym = float(y_m)
    if not (math.isfinite(xm) and math.isfinite(ym)):
        raise ValueError("Miss coordinates must be finite")
    sx = _pos_float(sigma_x_m, "sigma_x_m")
    sy = _pos_float(sigma_y_m, "sigma_y_m")
    r = _pos_float(hbr_m, "hbr_m")
    if type(panels) is not int or not 1 <= panels <= 64:
        raise ValueError("panels must be an integer in [1, 64]")

    # Substitute y = r * cos(phi), phi in [0, pi], removing endpoint sqrt(r^2 - y^2) singularity!
    edges = np.linspace(0.0, math.pi, panels + 1)
    sqrt2_sx = math.sqrt(2.0) * sx
    norm_y = 1.0 / (2.0 * math.sqrt(2.0 * math.pi) * sy)
    total = 0.0
    for a, b in zip(edges[:-1], edges[1:]):
        half = 0.5 * (b - a)
        mid = 0.5 * (a + b)
        phi = mid + half * _GL_NODES
        sin_p = np.sin(phi)
        y = r * np.cos(phi)
        dx = r * sin_p
        inner = np.array(
            [
                math.erf((float(d) - xm) / sqrt2_sx) + math.erf((float(d) + xm) / sqrt2_sx)
                for d in dx
            ],
            dtype=float,
        )
        gy = np.exp(-0.5 * ((y - ym) / sy) ** 2)
        integrand = norm_y * gy * inner * dx  # dy = -r sin(phi) dphi -> dx factor
        total += float(half * np.sum(_GL_WEIGHTS * integrand))
    return float(min(1.0, max(0.0, total)))


def max_collision_probability(
    x_m: float,
    y_m: float,
    sigma_x_m: float,
    sigma_y_m: float,
    hbr_m: float,
) -> Dict[str, float]:
    """Upper bound Pc_max over uniform covariance scaling k * (sigma_x, sigma_y)."""
    xm = float(x_m)
    ym = float(y_m)
    if not (math.isfinite(xm) and math.isfinite(ym)):
        raise ValueError("Miss coordinates must be finite")
    sx = _pos_float(sigma_x_m, "sigma_x_m")
    sy = _pos_float(sigma_y_m, "sigma_y_m")
    r = _pos_float(hbr_m, "hbr_m")
    if math.hypot(xm, ym) <= r:
        return dict(pc_max=1.0, optimal_scale=0.0)

    # Golden-section search in log10(k) over a wide bracket spanning dilution peak.
    lo, hi = -6.0, 6.0
    inv_phi = (math.sqrt(5.0) - 1.0) / 2.0

    def eval_logk(lk: float) -> float:
        k = 10.0**lk
        return alfano_pc_2d(xm, ym, sx * k, sy * k, r, panels=4)

    c = hi - inv_phi * (hi - lo)
    d = lo + inv_phi * (hi - lo)
    fc, fd = eval_logk(c), eval_logk(d)
    for _ in range(40):
        if fc < fd:
            lo = c
            c, fc = d, fd
            d = lo + inv_phi * (hi - lo)
            fd = eval_logk(d)
        else:
            hi = d
            d, fd = c, fc
            c = hi - inv_phi * (hi - lo)
            fc = eval_logk(c)
    best_lk = 0.5 * (lo + hi)
    best_k = 10.0**best_lk
    best_pc = alfano_pc_2d(xm, ym, sx * best_k, sy * best_k, r, panels=8)
    return dict(pc_max=best_pc, optimal_scale=best_k)


def conjunction_risk(
    r_rel_m: Any,
    v_rel_mps: Any,
    cov_combined_m2: Any,
    hbr_m: float,
) -> Dict[str, Any]:
    """Compute B-plane projection, Alfano 2D Pc, and probability-dilution bound."""
    r = _pos_float(hbr_m, "hbr_m")
    proj = b_plane_projection(r_rel_m, v_rel_mps, cov_combined_m2)
    xm, ym = proj["miss_principal_m"]
    sx = proj["sigma_minor_m"]
    sy = proj["sigma_major_m"]
    pc = alfano_pc_2d(xm, ym, sx, sy, r)
    peak = max_collision_probability(xm, ym, sx, sy, r)
    return dict(
        pc=pc,
        pc_max=peak["pc_max"],
        optimal_scale=peak["optimal_scale"],
        miss_m=float(np.linalg.norm(proj["miss_2d_m"])),
        hbr_m=r,
        dilution_warning=bool(peak["pc_max"] > 10.0 * max(pc, 1e-15) and peak["optimal_scale"] < 1.0),
        b_plane=proj,
        assumptions=list(ASSUMPTIONS),
        notice=NOTICE,
    )


def propagate_covariance(state, covariance, seconds):
    """Transport a 6×6 inertial SI covariance with a two-body Earth STM.

    Only for short coast arcs, with no maneuver, process noise or drag.
    """
    from .constants import BODIES_3D
    from .integrator import rk4

    x = np.asarray(state, dtype=object)
    p = np.asarray(covariance, dtype=object)
    if x.shape != (6,) or p.shape != (6, 6):
        raise ValueError("Expected a six-state and 6×6 covariance")
    if any(isinstance(v, (bool, np.bool_)) or not isinstance(v, (float,int,np.number))
           or np.iscomplexobj(v) or not math.isfinite(v) or abs(v)>1e14 for v in (*x,*p.flat)):
        raise ValueError("Require bounded finite SI values")
    p0 = _sym_pd(p, 6, "covariance")
    t = _pos_float(seconds, "seconds", allow_zero=True)
    if t > 3600. or np.linalg.norm(x[3:].astype(float)) > 20000:
        raise ValueError("Maximum arc 3600 s, maximum speed 20 km/s")
    mu = BODIES_3D["earth"].mu

    def rhs(_, y):
        r = y[:3]
        radius = np.linalg.norm(r)
        if not 6378137 <= radius <= 1e8:
            raise ValueError("Outside Earth coast domain")
        phi = y[6:].reshape(6,6)
        gradient = mu/radius**3 * (3*np.outer(r,r)/radius**2 - np.eye(3))
        return np.concatenate((y[3:6], -mu*r/radius**3, phi[3:].ravel(),
                               (gradient @ phi[:3]).ravel()))

    y = np.concatenate((x.astype(float),np.eye(6).ravel()))
    count = math.ceil(t/10)
    for i in range(count):
        y = rk4(rhs, i*t/count, y, t/count)
    rhs(t,y)
    phi = y[6:].reshape(6,6)
    return y[:6], _sym_pd(phi @ p0 @ phi.T, 6, "propagated covariance"), phi


def coast_encounter(primary, secondary, p_primary, p_secondary, seconds, hbr_m):
    """Project independent uncertainties at a supplied close-approach epoch."""
    a,pa,_ = propagate_covariance(primary,p_primary,seconds)
    b,pb,_ = propagate_covariance(secondary,p_secondary,seconds)
    delta = a-b
    result = conjunction_risk(delta[:3],delta[3:],(pa+pb)[:3,:3],hbr_m)
    result["assumptions"].append("Independent Earth two-body coasts to a user-supplied epoch. No TCA search, process noise, nonlinear Pc or multiple encounters.")
    result["combined_position_covariance_m2"] = (pa+pb)[:3,:3].tolist()
    result["along_track_time_offset_s"] = float(-delta[:3] @ delta[3:] / (delta[3:] @ delta[3:]))
    return result
