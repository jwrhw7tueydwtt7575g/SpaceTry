"""Sentman (1961) free-molecular flat-plate aerodynamics (pure NumPy / stdlib).

Implements Lee H. Sentman, "Free Molecule Flow Theory and Its Application to
the Determination of Aerodynamic Forces", Lockheed Missiles & Space Company
Report LMSC-448514, October 1961.

Assumes a Maxwellian free-stream gas, diffuse re-emission at effective
temperature T_r = T_inf + alpha_e * (T_wall - T_inf), and an isolated flat
plate in the free-molecular regime (Knudsen number >> 1). Does NOT model
rarefied transitional flow, shadowing across multi-panel geometries, or
atomic-oxygen surface chemistry / CLL angular scattering.

Decision support only. Not flight certification.
"""

from __future__ import annotations

import math
from typing import Dict

R_UNIVERSAL = 8.314462618  # J / (mol K)


def _num(value: object, name: str, lo: float, hi: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite number")
    out = float(value)
    if not math.isfinite(out) or not lo <= out <= hi:
        raise ValueError(f"{name} must be in [{lo}, {hi}]")
    return out


def molecular_speed_ratio(
    speed_mps: float, ambient_temp_k: float, molar_mass_kg_mol: float = 0.016
) -> float:
    """Molecular speed ratio s = V / sqrt(2 R T / M) (default M = 16 g/mol, atomic O)."""
    v = _num(speed_mps, "speed_mps", 0.0, 1e5)
    t_inf = _num(ambient_temp_k, "ambient_temp_k", 1.0, 20000.0)
    m_mol = _num(molar_mass_kg_mol, "molar_mass_kg_mol", 1e-4, 0.2)
    vm = math.sqrt(2.0 * R_UNIVERSAL * t_inf / m_mol)
    return v / vm


def _chi(x: float) -> float:
    return math.exp(-x * x) + math.sqrt(math.pi) * x * (1.0 + math.erf(x))


def _single_face_coeffs(
    s: float, theta_rad: float, tr_over_ti: float
) -> tuple[float, float]:
    sn = s * math.sin(theta_rad)
    st = math.sin(theta_rad)
    ct = math.cos(theta_rad)
    one_plus_erf = 1.0 + math.erf(sn)
    exp_term = math.exp(-sn * sn)
    chi = exp_term + math.sqrt(math.pi) * sn * one_plus_erf
    inv_s2 = 1.0 / (s * s)
    cp_i = (sn / (math.sqrt(math.pi) * s * s)) * exp_term + (st * st + 0.5 * inv_s2) * one_plus_erf
    cp_r = 0.5 * inv_s2 * math.sqrt(tr_over_ti) * chi
    cp = cp_i + cp_r
    ctau = ct * (exp_term / (math.sqrt(math.pi) * s) + st * one_plus_erf)
    return cp, ctau


def sentman_flat_plate(
    angle_of_attack_rad: float,
    speed_ratio: float,
    wall_temp_k: float = 300.0,
    ambient_temp_k: float = 900.0,
    accommodation: float = 1.0,
    two_sided: bool = True,
) -> Dict[str, float]:
    """Closed-form Sentman (1961) flat-plate aerodynamic coefficients.

    ``angle_of_attack_rad`` is in [0, pi/2] (0 = edge-on, pi/2 = normal to flow).
    Coefficients are referenced to the plate planform area ``A``.
    """
    theta = _num(angle_of_attack_rad, "angle_of_attack_rad", 0.0, math.pi / 2.0)
    s = _num(speed_ratio, "speed_ratio", 0.1, 1000.0)
    tw = _num(wall_temp_k, "wall_temp_k", 1.0, 5000.0)
    ti = _num(ambient_temp_k, "ambient_temp_k", 1.0, 20000.0)
    alpha_e = _num(accommodation, "accommodation", 0.0, 1.0)
    if type(two_sided) is not bool:
        raise ValueError("two_sided must be a boolean")
    tr = ti + alpha_e * (tw - ti)
    tr_over_ti = max(tr / ti, 1e-12)

    cp_front, ctau_front = _single_face_coeffs(s, theta, tr_over_ti)
    if two_sided:
        cp_back, ctau_back = _single_face_coeffs(s, -theta, tr_over_ti)
        cn = cp_front - cp_back
        ct = ctau_front + ctau_back
    else:
        cn = cp_front
        ct = ctau_front
    st, ct_ang = math.sin(theta), math.cos(theta)
    cd = cn * st + ct * ct_ang
    cl = cn * ct_ang - ct * st
    return dict(
        cd=cd,
        cl=cl,
        cn=cn,
        ct=ct,
        cp_front=cp_front,
        ctau_front=ctau_front,
        reflected_temp_k=tr,
    )
