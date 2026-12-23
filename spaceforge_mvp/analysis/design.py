"""First-order spacecraft design calculators.

These functions are analytic sizing tools for university courses, trade studies
and early mission screening. They deliberately do not replace propagation:
they assume ideal impulses, a spherical central body, circular eclipse geometry
and free-space radio propagation. Every result returns the assumptions so a
user can decide whether a more detailed study is required.
"""

from __future__ import annotations

import math
from typing import Any, Dict, Mapping

import numpy as np

from .constants import BODIES_3D, C, G0

SUN_SYNCHRONOUS_RATE_RAD_S = math.tau / (365.2422 * 86400.0)
BOLTZMANN_DBW_PER_K_HZ = -228.6

TOOLS = {
    "j2_rates": dict(
        description="First-order J2 secular rates and orbital period.",
        inputs=["mu_m3_s2", "radius_m", "j2", "semi_major_axis_m", "eccentricity", "inclination_rad"],
        equations=[
            "n = sqrt(mu / a^3); p = a (1 - e^2)",
            "Omega_dot = -3/2 n J2 (R/p)^2 cos(i)",
            "omega_dot = 3/4 n J2 (R/p)^2 (5 cos^2(i) - 1)",
            "M_dot = n + 3/4 n J2 (R/p)^2 sqrt(1-e^2) (3 cos^2(i) - 1)",
        ],
        assumptions=["Zonal J2 only, first order in J2, mean elements, no tesseral/tides/relativity."],
        source="design",
    ),
    "sun_synchronous_inclination": dict(
        description="Inclination that precesses eastward at the mean solar rate for a given a and e.",
        inputs=["mu_m3_s2", "radius_m", "j2", "semi_major_axis_m", "eccentricity"],
        optional=["target_raan_rate_rad_s"],
        equations=["cos(i) = -(2/3) (p/R)^2 (Omega_dot_sun) / (n J2)"],
        assumptions=["First-order J2, circular or low-eccentricity orbit, mean solar rate 2π/365.2422 day."],
        source="design",
    ),
    "beta_angle": dict(
        description="Angle between a circular orbit plane and the Sun direction.",
        inputs=["sun_vector_m", "orbit_normal"],
        equations=["beta = asin(unit(sun) dot unit(orbit_normal))"],
        assumptions=["Circular orbit, inertial axes; orbit normal is the unit angular-momentum direction."],
        source="power",
    ),
    "eclipse_fraction": dict(
        description="Fraction of a circular orbit in cylindrical shadow at a given beta angle.",
        inputs=["orbit_radius_m", "body_radius_m", "beta_rad"],
        equations=[
            "f = arccos(sqrt(r^2 - R^2) / (r cos(beta))) / pi for |beta| < asin(R/r), else 0",
        ],
        assumptions=["Spherical body, cylindrical umbra, no penumbra, circular orbit."],
        source="power",
    ),
    "hohmann": dict(
        description="Ideal coplanar two-burn Hohmann transfer and phase angle.",
        inputs=["mu_m3_s2", "r1_m", "r2_m"],
        equations=[
            "v_c = sqrt(mu/r); a_t = (r1+r2)/2",
            "dv1 = sqrt(mu(2/r1 - 1/a_t)) - sqrt(mu/r1)",
            "dv2 = sqrt(mu/r2) - sqrt(mu(2/r2 - 1/a_t))",
            "t = pi sqrt(a_t^3/mu); phase = pi - n2 t",
        ],
        assumptions=["Two impulsive burns at apsides, coplanar circular endpoints, no losses or plane change."],
        source="design",
    ),
    "bi_elliptic": dict(
        description="Ideal three-burn bi-elliptic transfer via apoapsis radius rb.",
        inputs=["mu_m3_s2", "r1_m", "r2_m", "rb_m"],
        equations=["Burn at r1 onto ellipse 1, burn at rb onto ellipse 2, circularize at r2."],
        assumptions=["rb > max(r1, r2), impulsive coplanar burns, no losses."],
        source="design",
    ),
    "plane_change": dict(
        description="Ideal impulsive speed change for a pure inclination change.",
        inputs=["speed_mps", "delta_inclination_rad"],
        equations=["dv = 2 v sin(|delta_i|/2)"],
        assumptions=["Impulsive burn at a node, same speed before and after, no combined altitude change."],
        source="design",
    ),
    "rocket_equation": dict(
        description="Tsiolkovsky ideal rocket equation for a single stage or specified mass ratio.",
        inputs=["isp_s", "m0_kg", "m1_kg"],
        equations=["dv = Isp g0 ln(m0/m1)"],
        assumptions=["Constant Isp, no gravity/drag/steering losses, no staging transient."],
        source="rocket",
    ),
    "propellant_for_delta_v": dict(
        description="Propellant mass required for a target ideal delta-v.",
        inputs=["isp_s", "m0_kg", "delta_v_mps"],
        equations=["m1 = m0 exp(-dv/(Isp g0)); propellant = m0 - m1"],
        assumptions=["Ideal rocket equation; positive delta-v; no residuals or reserves."],
        source="rocket",
    ),
    "slant_range": dict(
        description="Line-of-sight slant range from a ground station at elevation el to a satellite altitude h.",
        inputs=["altitude_m", "elevation_rad"],
        optional=["body_radius_m"],
        equations=["d = sqrt((R+h)^2 - (R cos el)^2) - R sin el"],
        assumptions=["Spherical Earth, stationary station, geometric LOS."],
        source="link",
    ),
    "lambert": dict(
        description="Zero-revolution two-body Lambert transfer between two position vectors.",
        inputs=["mu_m3_s2", "r1_m", "r2_m", "time_s"],
        optional=["prograde", "transfer_angle_rad"],
        equations=[
            "Universal-variable Kepler equation with Stumpff C(z), S(z)",
            "Lagrange f,g coefficients recover initial and final velocity",
        ],
        assumptions=[
            "Two-body vacuum, zero revolutions, non-collinear endpoints; no multi-rev, third bodies, thrust or plane ambiguity beyond the selected transfer angle.",
        ],
        source="design",
    ),
    "lambert_multirev": dict(
        description="Multi-revolution (1–10 complete orbits) two-body elliptic Lambert transfer.",
        inputs=["mu_m3_s2", "r1_m", "r2_m", "time_s", "revolutions"],
        optional=["prograde", "transfer_angle_rad", "branch"],
        equations=[
            "Universal-variable elliptic branch s = sqrt(z) in (2*pi*N, 2*pi*(N+1))",
            "Half-angle forms avoid cancellation near 2*pi*N asymptotes; golden-section locates minimum TOF",
            "Bisection resolves the selected 'left' (low-z) or 'right' (high-z) root",
        ],
        assumptions=[
            "Two-body vacuum, elliptic multi-revolution transfer (1 <= revolutions <= 10), non-collinear endpoints.",
            "Requires time_s >= minimum feasible time of flight for the chosen revolution count.",
            "No perturbations, finite burns or operational phasing constraints.",
        ],
        source="design",
    ),
    "lambert_transfer_scan": dict(
        description="Bounded scan over 0..max_revolutions Lambert transfers with optional impulsive delta-v ranking.",
        inputs=["mu_m3_s2", "r1_m", "r2_m", "time_s"],
        optional=[
            "max_revolutions",
            "prograde",
            "transfer_angle_rad",
            "v1_initial_mps",
            "v2_target_mps",
        ],
        equations=[
            "Evaluates zero-rev universal-variable Lambert and both left/right branches for 1 <= N <= max_revolutions",
            "When initial/target velocities are given: dv1 = ||v1 - v1_initial||, dv2 = ||v2_target - v2||",
        ],
        assumptions=[
            "Two-body vacuum, zero-thrust coasting between impulsive endpoints, fixed integer revolutions per branch.",
            "Bounded to max_revolutions in [0, 10]; infeasible revolution counts are reported explicitly.",
            "No perturbations, finite-burn losses, eclipses or operational mission constraints.",
        ],
        source="design",
    ),
    "fspl": dict(
        description="Free-space path loss (dB) at frequency and geometric distance.",
        inputs=["frequency_hz", "distance_m"],
        equations=["FSPL_dB = 20 log10(4 pi d f / c)"],
        assumptions=["Far field, isotropic spreading, no atmosphere, rain or polarization loss; ITU-R P.525 form."],
        source="link",
    ),
    "link_budget": dict(
        description="Free-space C/N0, Eb/N0 and link margin for a digital link.",
        inputs=[
            "eirp_dbw",
            "g_over_t_dbk",
            "frequency_hz",
            "distance_m",
            "data_rate_bps",
            "required_eb_n0_db",
        ],
        optional=["other_losses_db"],
        equations=[
            "FSPL = 20 log10(4 pi d f / c)",
            "C/N0 = EIRP - FSPL + G/T - 10 log10(k) - other_losses",
            "Eb/N0 = C/N0 - 10 log10(R_b); margin = Eb/N0 - (Eb/N0)_required",
        ],
        assumptions=["Point-to-point free-space link, constant data rate, no interference/rain/depointing unless in other_losses_db."],
        source="link",
    ),
}


def _num(value: Any, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite number")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"{name} must be finite")
    return result


def _positive(value: Any, name: str) -> float:
    result = _num(value, name)
    if result <= 0:
        raise ValueError(f"{name} must be positive")
    return result


def _vector3(value: Any, name: str) -> np.ndarray:
    if not isinstance(value, (list, tuple, np.ndarray)) or len(value) != 3:
        raise ValueError(f"{name} must contain three numbers")
    arr = np.array([_num(x, name) for x in value], dtype=float)
    if not np.isfinite(arr).all() or np.linalg.norm(arr) < 1e-15:
        raise ValueError(f"{name} must be a finite nonzero vector")
    return arr


def _flag(value: Any, name: str, default: bool) -> bool:
    if value is None:
        return default
    if type(value) is not bool:
        raise ValueError(f"{name} must be a boolean")
    return value


def _stumpff(z: float) -> tuple[float, float]:
    if z > 1e-8:
        s = math.sqrt(z)
        return (1.0 - math.cos(s)) / z, (s - math.sin(s)) / (s**3)
    if z < -1e-8:
        s = math.sqrt(-z)
        return (math.cosh(s) - 1.0) / (-z), (math.sinh(s) - s) / (s**3)
    return (
        0.5 - z / 24.0 + z * z / 720.0 - z**3 / 40320.0,
        1.0 / 6.0 - z / 120.0 + z * z / 5040.0 - z**3 / 362880.0,
    )


def _unit(arr: np.ndarray) -> np.ndarray:
    return arr / np.linalg.norm(arr)


def _result(tool: str, inputs: Dict[str, Any], result: Dict[str, Any]) -> Dict[str, Any]:
    meta = TOOLS[tool]
    return dict(
        tool=tool,
        inputs=inputs,
        result=result,
        equations=meta["equations"],
        assumptions=meta["assumptions"],
        source=meta["source"],
        notice="First-order design aid only. Not flight certification.",
    )


def j2_rates(
    mu_m3_s2: float,
    radius_m: float,
    j2: float,
    semi_major_axis_m: float,
    eccentricity: float,
    inclination_rad: float,
) -> Dict[str, Any]:
    mu = _positive(mu_m3_s2, "mu_m3_s2")
    radius = _positive(radius_m, "radius_m")
    j2v = _num(j2, "j2")
    a = _positive(semi_major_axis_m, "semi_major_axis_m")
    e = _num(eccentricity, "eccentricity")
    inc = _num(inclination_rad, "inclination_rad")
    if a <= radius:
        raise ValueError("semi_major_axis_m must be above the reference radius")
    if not 0 <= e < 1:
        raise ValueError("eccentricity must satisfy 0 <= e < 1")
    if not 0 <= inc <= math.pi:
        raise ValueError("inclination_rad must be in [0, pi]")
    p = a * (1 - e * e)
    n = math.sqrt(mu / a**3)
    factor = 1.5 * n * j2v * (radius / p) ** 2
    c = math.cos(inc)
    raan = -factor * c
    argp = 0.5 * factor * (5 * c * c - 1)
    mean = n + 0.5 * factor * math.sqrt(1 - e * e) * (3 * c * c - 1)
    return _result(
        "j2_rates",
        dict(
            mu_m3_s2=mu,
            radius_m=radius,
            j2=j2v,
            semi_major_axis_m=a,
            eccentricity=e,
            inclination_rad=inc,
        ),
        dict(
            semi_latus_rectum_m=p,
            mean_motion_rad_s=n,
            period_s=math.tau / n,
            raan_rate_rad_s=raan,
            arg_perigee_rate_rad_s=argp,
            mean_anomaly_rate_rad_s=mean,
            raan_period_days=(math.tau / abs(raan) / 86400 if raan else None),
        ),
    )


def sun_synchronous_inclination(
    mu_m3_s2: float,
    radius_m: float,
    j2: float,
    semi_major_axis_m: float,
    eccentricity: float = 0.0,
    target_raan_rate_rad_s: float = SUN_SYNCHRONOUS_RATE_RAD_S,
) -> Dict[str, Any]:
    mu = _positive(mu_m3_s2, "mu_m3_s2")
    radius = _positive(radius_m, "radius_m")
    j2v = _num(j2, "j2")
    a = _positive(semi_major_axis_m, "semi_major_axis_m")
    e = _num(eccentricity, "eccentricity")
    target = _num(target_raan_rate_rad_s, "target_raan_rate_rad_s")
    if a <= radius or not 0 <= e < 1:
        raise ValueError("Check semi-major axis and eccentricity")
    if j2v == 0 or target == 0:
        raise ValueError("j2 and target_raan_rate_rad_s must be nonzero")
    p = a * (1 - e * e)
    n = math.sqrt(mu / a**3)
    cosine = -(2 / 3) * (p / radius) ** 2 * target / (n * j2v)
    if abs(cosine) > 1:
        raise ValueError("No sun-synchronous inclination exists for these inputs")
    inc = math.acos(cosine)
    return _result(
        "sun_synchronous_inclination",
        dict(
            mu_m3_s2=mu,
            radius_m=radius,
            j2=j2v,
            semi_major_axis_m=a,
            eccentricity=e,
            target_raan_rate_rad_s=target,
        ),
        dict(
            inclination_rad=inc,
            inclination_deg=math.degrees(inc),
            target_raan_period_days=math.tau / abs(target) / 86400,
        ),
    )


def beta_angle(sun_vector_m: Any, orbit_normal: Any) -> Dict[str, Any]:
    sun = _vector3(sun_vector_m, "sun_vector_m")
    normal = _vector3(orbit_normal, "orbit_normal")
    value = float(np.clip(_unit(sun) @ _unit(normal), -1.0, 1.0))
    beta = math.asin(value)
    return _result(
        "beta_angle",
        dict(sun_vector_m=sun.tolist(), orbit_normal=normal.tolist()),
        dict(beta_rad=beta, beta_deg=math.degrees(beta)),
    )


def eclipse_fraction(
    orbit_radius_m: float, body_radius_m: float, beta_rad: float
) -> Dict[str, Any]:
    r = _positive(orbit_radius_m, "orbit_radius_m")
    body = _positive(body_radius_m, "body_radius_m")
    beta = _num(beta_rad, "beta_rad")
    if r <= body:
        raise ValueError("orbit_radius_m must exceed body_radius_m")
    if abs(beta) >= math.pi / 2:
        # Pole-on geometry: no occultation by a convex body on a circular orbit.
        fraction = 0.0
        critical = math.asin(body / r)
        return _result(
            "eclipse_fraction",
            dict(orbit_radius_m=r, body_radius_m=body, beta_rad=beta),
            dict(
                eclipse_fraction=fraction,
                sunlight_fraction=1.0,
                critical_beta_rad=critical,
                critical_beta_deg=math.degrees(critical),
                eclipse_duration_s=None,
            ),
        )
    critical = math.asin(body / r)
    if abs(beta) >= critical:
        fraction = 0.0
    else:
        ratio = math.sqrt(r * r - body * body) / (r * math.cos(beta))
        fraction = math.acos(min(1.0, max(-1.0, ratio))) / math.pi
    # Return duration only when the caller supplies an orbit; derive it from r
    # with a unit gravitational parameter note is not attempted. Keep fraction.
    return _result(
        "eclipse_fraction",
        dict(orbit_radius_m=r, body_radius_m=body, beta_rad=beta),
        dict(
            eclipse_fraction=fraction,
            sunlight_fraction=1.0 - fraction,
            critical_beta_rad=critical,
            critical_beta_deg=math.degrees(critical),
        ),
    )


def hohmann(mu_m3_s2: float, r1_m: float, r2_m: float) -> Dict[str, Any]:
    mu = _positive(mu_m3_s2, "mu_m3_s2")
    r1 = _positive(r1_m, "r1_m")
    r2 = _positive(r2_m, "r2_m")
    a_t = (r1 + r2) / 2
    if r1 == r2:
        return _result(
            "hohmann",
            dict(mu_m3_s2=mu, r1_m=r1, r2_m=r2),
            dict(
                delta_v1_mps=0.0,
                delta_v2_mps=0.0,
                total_delta_v_mps=0.0,
                transfer_time_s=0.0,
                transfer_semi_major_axis_m=a_t,
                phase_angle_rad=0.0,
            ),
        )
    v1 = math.sqrt(mu / r1)
    v2 = math.sqrt(mu / r2)
    vp = math.sqrt(mu * (2 / r1 - 1 / a_t))
    va = math.sqrt(mu * (2 / r2 - 1 / a_t))
    dv1 = abs(vp - v1)
    dv2 = abs(v2 - va)
    t = math.pi * math.sqrt(a_t**3 / mu)
    n2 = math.sqrt(mu / r2**3)
    phase = math.pi - n2 * t
    return _result(
        "hohmann",
        dict(mu_m3_s2=mu, r1_m=r1, r2_m=r2),
        dict(
            delta_v1_mps=dv1,
            delta_v2_mps=dv2,
            total_delta_v_mps=dv1 + dv2,
            transfer_time_s=t,
            transfer_semi_major_axis_m=a_t,
            phase_angle_rad=phase,
        ),
    )


def bi_elliptic(
    mu_m3_s2: float, r1_m: float, r2_m: float, rb_m: float
) -> Dict[str, Any]:
    mu = _positive(mu_m3_s2, "mu_m3_s2")
    r1 = _positive(r1_m, "r1_m")
    r2 = _positive(r2_m, "r2_m")
    rb = _positive(rb_m, "rb_m")
    if not rb > max(r1, r2):
        raise ValueError("rb_m must exceed both endpoint radii")
    a1 = (r1 + rb) / 2
    a2 = (r2 + rb) / 2
    v1 = math.sqrt(mu / r1)
    v2 = math.sqrt(mu / r2)
    vp1 = math.sqrt(mu * (2 / r1 - 1 / a1))
    va1 = math.sqrt(mu * (2 / rb - 1 / a1))
    vp2 = math.sqrt(mu * (2 / rb - 1 / a2))
    va2 = math.sqrt(mu * (2 / r2 - 1 / a2))
    dv1 = abs(vp1 - v1)
    dv2 = abs(vp2 - va1)
    dv3 = abs(v2 - va2)
    t = math.pi * math.sqrt(a1**3 / mu) + math.pi * math.sqrt(a2**3 / mu)
    return _result(
        "bi_elliptic",
        dict(mu_m3_s2=mu, r1_m=r1, r2_m=r2, rb_m=rb),
        dict(
            delta_v1_mps=dv1,
            delta_v2_mps=dv2,
            delta_v3_mps=dv3,
            total_delta_v_mps=dv1 + dv2 + dv3,
            transfer_time_s=t,
            ellipse1_semi_major_axis_m=a1,
            ellipse2_semi_major_axis_m=a2,
        ),
    )


def plane_change(speed_mps: float, delta_inclination_rad: float) -> Dict[str, Any]:
    v = _positive(speed_mps, "speed_mps")
    di = _num(delta_inclination_rad, "delta_inclination_rad")
    if not 0 <= abs(di) <= math.pi:
        raise ValueError("delta_inclination_rad must be in [-pi, pi]")
    dv = 2 * v * math.sin(abs(di) / 2)
    return _result(
        "plane_change",
        dict(speed_mps=v, delta_inclination_rad=di),
        dict(delta_v_mps=dv),
    )


def rocket_equation(isp_s: float, m0_kg: float, m1_kg: float) -> Dict[str, Any]:
    isp = _positive(isp_s, "isp_s")
    m0 = _positive(m0_kg, "m0_kg")
    m1 = _positive(m1_kg, "m1_kg")
    if m1 > m0:
        raise ValueError("m1_kg cannot exceed m0_kg")
    ratio = m0 / m1
    dv = isp * G0 * math.log(ratio)
    return _result(
        "rocket_equation",
        dict(isp_s=isp, m0_kg=m0, m1_kg=m1),
        dict(delta_v_mps=dv, propellant_kg=m0 - m1, mass_ratio=ratio),
    )


def propellant_for_delta_v(
    isp_s: float, m0_kg: float, delta_v_mps: float
) -> Dict[str, Any]:
    isp = _positive(isp_s, "isp_s")
    m0 = _positive(m0_kg, "m0_kg")
    dv = _num(delta_v_mps, "delta_v_mps")
    if dv < 0:
        raise ValueError("delta_v_mps must be nonnegative")
    m1 = m0 * math.exp(-dv / (isp * G0))
    if m1 <= 0.0:
        raise ValueError("delta_v_mps exceeds floating-point mass-ratio precision")
    return _result(
        "propellant_for_delta_v",
        dict(isp_s=isp, m0_kg=m0, delta_v_mps=dv),
        dict(final_mass_kg=m1, propellant_kg=m0 - m1, mass_ratio=m0 / m1),
    )


def slant_range(
    altitude_m: float, elevation_rad: float, body_radius_m: float = BODIES_3D["earth"].radius
) -> Dict[str, Any]:
    altitude = _positive(altitude_m, "altitude_m")
    elevation = _num(elevation_rad, "elevation_rad")
    radius = _positive(body_radius_m, "body_radius_m")
    if not -math.pi / 2 <= elevation <= math.pi / 2:
        raise ValueError("elevation_rad must be in [-pi/2, pi/2]")
    if elevation < 0:
        raise ValueError("elevation_rad must be nonnegative for a visible pass")
    r_sat = radius + altitude
    d = math.sqrt(max(0.0, r_sat * r_sat - (radius * math.cos(elevation)) ** 2)) - radius * math.sin(elevation)
    return _result(
        "slant_range",
        dict(altitude_m=altitude, elevation_rad=elevation, body_radius_m=radius),
        dict(slant_range_m=d),
    )


def fspl(frequency_hz: float, distance_m: float) -> Dict[str, Any]:
    frequency = _positive(frequency_hz, "frequency_hz")
    distance = _positive(distance_m, "distance_m")
    loss = 20 * math.log10(4 * math.pi * distance * frequency / C)
    return _result(
        "fspl",
        dict(frequency_hz=frequency, distance_m=distance),
        dict(fspl_db=loss),
    )


def link_budget(
    eirp_dbw: float,
    g_over_t_dbk: float,
    frequency_hz: float,
    distance_m: float,
    data_rate_bps: float,
    required_eb_n0_db: float,
    other_losses_db: float = 0.0,
) -> Dict[str, Any]:
    eirp = _num(eirp_dbw, "eirp_dbw")
    gt = _num(g_over_t_dbk, "g_over_t_dbk")
    frequency = _positive(frequency_hz, "frequency_hz")
    distance = _positive(distance_m, "distance_m")
    rate = _positive(data_rate_bps, "data_rate_bps")
    required = _num(required_eb_n0_db, "required_eb_n0_db")
    other = _num(other_losses_db, "other_losses_db")
    path_loss = 20 * math.log10(4 * math.pi * distance * frequency / C)
    cn0 = eirp - path_loss + gt - BOLTZMANN_DBW_PER_K_HZ - other
    eb_n0 = cn0 - 10 * math.log10(rate)
    margin = eb_n0 - required
    return _result(
        "link_budget",
        dict(
            eirp_dbw=eirp,
            g_over_t_dbk=gt,
            frequency_hz=frequency,
            distance_m=distance,
            data_rate_bps=rate,
            required_eb_n0_db=required,
            other_losses_db=other,
        ),
        dict(
            fspl_db=path_loss,
            received_cn0_db_hz=cn0,
            eb_n0_db=eb_n0,
            link_margin_db=margin,
            closes=margin >= 0,
        ),
    )


def lambert(
    mu_m3_s2: float,
    r1_m: Any,
    r2_m: Any,
    time_s: float,
    prograde: bool = True,
    transfer_angle_rad: float | None = None,
) -> Dict[str, Any]:
    """Solve the zero-revolution Lambert problem via universal variables."""
    mu = _positive(mu_m3_s2, "mu_m3_s2")
    r1_vec = _vector3(r1_m, "r1_m")
    r2_vec = _vector3(r2_m, "r2_m")
    tof = _positive(time_s, "time_s")
    prograde = _flag(prograde, "prograde", True)
    r1 = float(np.linalg.norm(r1_vec))
    r2 = float(np.linalg.norm(r2_vec))
    cosine = float(np.clip(r1_vec @ r2_vec / (r1 * r2), -1.0, 1.0))
    cross = np.cross(r1_vec, r2_vec)
    base = math.acos(cosine)
    if transfer_angle_rad is not None:
        angle = _num(transfer_angle_rad, "transfer_angle_rad")
        if not 0 < angle < math.tau:
            raise ValueError("transfer_angle_rad must be in (0, 2*pi)")
    else:
        angle = base
        if abs(cross[2]) > 1e-9:
            if (prograde and cross[2] < 0) or (not prograde and cross[2] > 0):
                angle = math.tau - base
        elif not prograde and base > 1e-9:
            # Polar/ambiguous plane: prograde selects the short arc by default.
            angle = math.tau - base
    if angle < 1e-6 or abs(angle - math.pi) < 1e-6 or angle > math.tau - 1e-6:
        raise ValueError(
            "Lambert endpoints are nearly collinear or opposite; choose a non-degenerate transfer angle"
        )
    sin_angle = math.sin(angle)
    one_minus_cos = 1.0 - math.cos(angle)
    if abs(one_minus_cos) < 1e-12:
        raise ValueError("Lambert transfer angle is degenerate")
    A = sin_angle * math.sqrt(r1 * r2 / one_minus_cos)

    def time_at(z: float) -> tuple[float | None, float, float, float]:
        C, S = _stumpff(z)
        if C <= 0 or not math.isfinite(C):
            return None, 0.0, C, S
        y = r1 + r2 + A * (z * S - 1.0) / math.sqrt(C)
        if y < 0 or not math.isfinite(y):
            return None, y, C, S
        x = math.sqrt(y / C)
        value = (x**3 * S + A * math.sqrt(y)) / math.sqrt(mu)
        return value, y, C, S

    z_high = 4.0 * math.pi**2 - 1e-4
    t0, _, _, _ = time_at(0.0)
    if t0 is None:
        raise ValueError("No valid Lambert geometry for these inputs")
    if t0 >= tof:
        # Need z <= 0. Keep a valid upper bracket at z=0 and walk downward
        # until the universal time drops to or below the requested time.
        high = 0.0
        low = None
        probe = -1.0
        previous = 0.0
        while probe >= -2500.0:
            value, y, _, _ = time_at(probe)
            if value is None or y <= 0:
                break
            if value <= tof:
                low = probe
                high = previous
                break
            previous = probe
            probe *= 2.0
        if low is None:
            raise ValueError("No zero-revolution Lambert solution for this time")
    else:
        value_high, _, _, _ = time_at(z_high)
        if value_high is None or value_high < tof:
            high = z_high
            remaining = 80
            while (
                (value_high is None or value_high < tof)
                and high > 0
                and remaining
            ):
                high *= 0.5
                value_high, _, _, _ = time_at(high)
                remaining -= 1
            if value_high is None or value_high < tof:
                raise ValueError("No zero-revolution Lambert solution for this time")
        else:
            high = z_high
        low = 0.0
    if low >= high:
        raise ValueError("No zero-revolution Lambert solution for this time")

    for _ in range(120):
        mid = 0.5 * (low + high)
        value, y, _, _ = time_at(mid)
        if value is None:
            # y is monotonic on this branch; move away from the invalid end.
            low = mid
            continue
        if abs(value - tof) <= 1e-10 * max(1.0, tof) or high - low <= 1e-13:
            low = high = mid
            break
        if value < tof:
            low = mid
        else:
            high = mid
    z_root = 0.5 * (low + high)
    value, y, C, S = time_at(z_root)
    if value is None or y <= 0:
        raise ValueError("No zero-revolution Lambert solution for this time")
    f = 1.0 - y / r1
    g = A * math.sqrt(y / mu)
    if abs(g) < 1e-12:
        raise ValueError("Lambert geometry is singular")
    gdot = 1.0 - y / r2
    v1 = (r2_vec - f * r1_vec) / g
    v2 = (gdot * r2_vec - r1_vec) / g
    # Elliptic/hyperbolic energy for the returned leg; report only finite values.
    energy = float(v1 @ v1) / 2 - mu / r1
    return _result(
        "lambert",
        dict(
            mu_m3_s2=mu,
            r1_m=r1_vec.tolist(),
            r2_m=r2_vec.tolist(),
            time_s=tof,
            prograde=prograde,
            transfer_angle_rad=angle,
        ),
        dict(
            v1_mps=v1.tolist(),
            v2_mps=v2.tolist(),
            transfer_angle_rad=angle,
            transfer_angle_deg=math.degrees(angle),
            f=f,
            g=g,
            gdot=gdot,
            semi_major_axis_m=(-mu / (2 * energy) if energy < 0 else None),
            universal_z=z_root,
        ),
    )


def lambert_multirev(
    mu_m3_s2: float,
    r1_m: Any,
    r2_m: Any,
    time_s: float,
    revolutions: int,
    prograde: bool = True,
    transfer_angle_rad: float | None = None,
    branch: str = "left",
) -> Dict[str, Any]:
    """Solve the multi-revolution elliptic Lambert problem on s = sqrt(z)."""
    mu = _positive(mu_m3_s2, "mu_m3_s2")
    r1_vec = _vector3(r1_m, "r1_m")
    r2_vec = _vector3(r2_m, "r2_m")
    tof = _positive(time_s, "time_s")
    if type(revolutions) is not int or not 1 <= revolutions <= 10:
        raise ValueError("revolutions must be an integer in [1, 10]")
    prograde = _flag(prograde, "prograde", True)
    if branch not in ("left", "right"):
        raise ValueError("branch must be 'left' or 'right'")
    r1 = float(np.linalg.norm(r1_vec))
    r2 = float(np.linalg.norm(r2_vec))
    cosine = float(np.clip(r1_vec @ r2_vec / (r1 * r2), -1.0, 1.0))
    cross = np.cross(r1_vec, r2_vec)
    base = math.acos(cosine)
    if transfer_angle_rad is not None:
        angle = _num(transfer_angle_rad, "transfer_angle_rad")
        if not 0 < angle < math.tau:
            raise ValueError("transfer_angle_rad must be in (0, 2*pi)")
    else:
        angle = base
        if abs(cross[2]) > 1e-9:
            if (prograde and cross[2] < 0) or (not prograde and cross[2] > 0):
                angle = math.tau - base
        elif not prograde and base > 1e-9:
            angle = math.tau - base
    if angle < 1e-6 or abs(angle - math.pi) < 1e-6 or angle > math.tau - 1e-6:
        raise ValueError(
            "Lambert endpoints are nearly collinear or opposite; choose a non-degenerate transfer angle"
        )
    one_minus_cos = 1.0 - math.cos(angle)
    A = math.sin(angle) * math.sqrt(r1 * r2 / one_minus_cos)
    sign_n = -1.0 if revolutions % 2 else 1.0
    s_start = math.tau * revolutions
    s_end = math.tau * (revolutions + 1)

    def eval_s(s: float) -> tuple[float | None, float, float]:
        psi = 0.5 * s
        sin_psi = math.sin(psi)
        cos_psi = math.cos(psi)
        C = 2.0 * sin_psi * sin_psi / (s * s)
        S = (s - math.sin(s)) / (s**3)
        if C <= 0.0 or not math.isfinite(C):
            return None, 0.0, C
        y = r1 + r2 - sign_n * A * math.sqrt(2.0) * cos_psi
        if y <= 0.0 or not math.isfinite(y):
            return None, y, C
        x = math.sqrt(y / C)
        value = (x**3 * S + A * math.sqrt(y)) / math.sqrt(mu)
        if not math.isfinite(value):
            return None, y, C
        return value, y, C

    # Locate the unique minimum TOF on (2*pi*N, 2*pi*(N+1)) using golden-section.
    pad = 1e-4
    a_g = s_start + pad
    b_g = s_end - pad
    inv_phi = (math.sqrt(5.0) - 1.0) * 0.5
    c_g = b_g - inv_phi * (b_g - a_g)
    d_g = a_g + inv_phi * (b_g - a_g)
    fc = eval_s(c_g)[0]
    fd = eval_s(d_g)[0]
    if fc is None or fd is None:
        raise ValueError("No valid multi-revolution Lambert geometry")
    for _ in range(100):
        if abs(b_g - a_g) < 1e-12:
            break
        if fc < fd:
            b_g = d_g
            d_g = c_g
            fd = fc
            c_g = b_g - inv_phi * (b_g - a_g)
            fc = eval_s(c_g)[0]
        else:
            a_g = c_g
            c_g = d_g
            fc = fd
            d_g = a_g + inv_phi * (b_g - a_g)
            fd = eval_s(d_g)[0]
        if fc is None or fd is None:
            raise ValueError("No valid multi-revolution Lambert geometry")
    s_min = 0.5 * (a_g + b_g)
    t_min, _, _ = eval_s(s_min)
    if t_min is None:
        raise ValueError("No valid multi-revolution Lambert minimum time")
    if tof < t_min - 1e-9 * max(1.0, t_min):
        raise ValueError(
            f"Requested time_s ({tof:.3f} s) is below the minimum {revolutions}-revolution TOF ({t_min:.3f} s)"
        )

    if abs(tof - t_min) <= 1e-9 * max(1.0, t_min):
        s_root = s_min
    else:
        if branch == "left":
            # t(s) decreases strictly from +inf at s_start to t_min at s_min.
            high = s_min
            delta = min(0.1, 0.25 * (s_min - s_start))
            low = s_start + delta
            val_low = eval_s(low)[0]
            while (val_low is None or val_low < tof) and delta > 1e-11:
                delta *= 0.25
                low = s_start + delta
                val_low = eval_s(low)[0]
            if val_low is None or val_low < tof:
                raise ValueError("Could not bracket left multi-revolution Lambert root")
            for _ in range(120):
                mid = 0.5 * (low + high)
                val = eval_s(mid)[0]
                if val is None or val > tof:
                    low = mid
                else:
                    high = mid
                if abs((val if val is not None else tof + 1.0) - tof) <= 1e-10 * max(1.0, tof) or high - low <= 1e-13:
                    break
            s_root = 0.5 * (low + high)
        else:
            # t(s) increases strictly from t_min at s_min to +inf at s_end.
            low = s_min
            delta = min(0.1, 0.25 * (s_end - s_min))
            high = s_end - delta
            val_high = eval_s(high)[0]
            while (val_high is None or val_high < tof) and delta > 1e-11:
                delta *= 0.25
                high = s_end - delta
                val_high = eval_s(high)[0]
            if val_high is None or val_high < tof:
                raise ValueError("Could not bracket right multi-revolution Lambert root")
            for _ in range(120):
                mid = 0.5 * (low + high)
                val = eval_s(mid)[0]
                if val is None or val > tof:
                    high = mid
                else:
                    low = mid
                if abs((val if val is not None else tof + 1.0) - tof) <= 1e-10 * max(1.0, tof) or high - low <= 1e-13:
                    break
            s_root = 0.5 * (low + high)

    value, y, _ = eval_s(s_root)
    if value is None or y <= 0.0:
        raise ValueError("No multi-revolution Lambert solution converged")
    f = 1.0 - y / r1
    g = A * math.sqrt(y / mu)
    if abs(g) < 1e-12:
        raise ValueError("Lambert geometry is singular")
    gdot = 1.0 - y / r2
    v1 = (r2_vec - f * r1_vec) / g
    v2 = (gdot * r2_vec - r1_vec) / g
    energy = float(v1 @ v1) / 2.0 - mu / r1
    sma = -mu / (2.0 * energy) if energy < 0.0 else None
    period = math.tau * math.sqrt(sma**3 / mu) if sma is not None else None
    return _result(
        "lambert_multirev",
        dict(
            mu_m3_s2=mu,
            r1_m=r1_vec.tolist(),
            r2_m=r2_vec.tolist(),
            time_s=tof,
            revolutions=revolutions,
            prograde=prograde,
            transfer_angle_rad=angle,
            branch=branch,
        ),
        dict(
            v1_mps=v1.tolist(),
            v2_mps=v2.tolist(),
            revolutions=revolutions,
            branch=branch,
            transfer_angle_rad=angle,
            transfer_angle_deg=math.degrees(angle),
            min_time_s=t_min,
            f=f,
            g=g,
            gdot=gdot,
            semi_major_axis_m=sma,
            period_s=period,
            universal_z=s_root * s_root,
        ),
    )


def lambert_transfer_scan(
    mu_m3_s2: float,
    r1_m: Any,
    r2_m: Any,
    time_s: float,
    max_revolutions: int = 3,
    prograde: bool = True,
    transfer_angle_rad: float | None = None,
    v1_initial_mps: Any | None = None,
    v2_target_mps: Any | None = None,
) -> Dict[str, Any]:
    """Scan 0..max_revolutions Lambert transfers and rank feasible branches."""
    mu = _positive(mu_m3_s2, "mu_m3_s2")
    r1_vec = _vector3(r1_m, "r1_m")
    r2_vec = _vector3(r2_m, "r2_m")
    tof = _positive(time_s, "time_s")
    if type(max_revolutions) is not int or not 0 <= max_revolutions <= 10:
        raise ValueError("max_revolutions must be an integer in [0, 10]")
    prograde = _flag(prograde, "prograde", True)
    v1_init = None
    v2_tgt = None
    if v1_initial_mps is not None:
        if not isinstance(v1_initial_mps, (list, tuple, np.ndarray)) or len(v1_initial_mps) != 3:
            raise ValueError("v1_initial_mps must contain three numbers")
        v1_init = np.array([_num(x, "v1_initial_mps") for x in v1_initial_mps], dtype=float)
    if v2_target_mps is not None:
        if not isinstance(v2_target_mps, (list, tuple, np.ndarray)) or len(v2_target_mps) != 3:
            raise ValueError("v2_target_mps must contain three numbers")
        v2_tgt = np.array([_num(x, "v2_target_mps") for x in v2_target_mps], dtype=float)

    solutions: list[Dict[str, Any]] = []
    infeasible: list[Dict[str, Any]] = []

    def decorate(sol: Dict[str, Any], rev: int, branch: str | None) -> Dict[str, Any]:
        v1 = np.asarray(sol["v1_mps"], dtype=float)
        v2 = np.asarray(sol["v2_mps"], dtype=float)
        dv1 = float(np.linalg.norm(v1 - v1_init)) if v1_init is not None else None
        dv2 = float(np.linalg.norm(v2_tgt - v2)) if v2_tgt is not None else None
        total_dv = (dv1 + dv2) if (dv1 is not None and dv2 is not None) else None
        return dict(
            revolutions=rev,
            branch=branch,
            v1_mps=sol["v1_mps"],
            v2_mps=sol["v2_mps"],
            semi_major_axis_m=sol.get("semi_major_axis_m"),
            period_s=sol.get("period_s"),
            min_time_s=sol.get("min_time_s"),
            universal_z=sol["universal_z"],
            departure_delta_v_mps=dv1,
            arrival_delta_v_mps=dv2,
            total_delta_v_mps=total_dv,
            speed_v1_mps=float(np.linalg.norm(v1)),
        )

    try:
        z0 = lambert(mu, r1_vec, r2_vec, tof, prograde=prograde, transfer_angle_rad=transfer_angle_rad)["result"]
        solutions.append(decorate(z0, 0, None))
    except ValueError as exc:
        infeasible.append(dict(revolutions=0, reason=str(exc)))

    for rev in range(1, max_revolutions + 1):
        rev_failed = None
        for branch in ("left", "right"):
            try:
                res = lambert_multirev(
                    mu,
                    r1_vec,
                    r2_vec,
                    tof,
                    revolutions=rev,
                    prograde=prograde,
                    transfer_angle_rad=transfer_angle_rad,
                    branch=branch,
                )["result"]
                solutions.append(decorate(res, rev, branch))
            except ValueError as exc:
                rev_failed = str(exc)
                if "below the minimum" in rev_failed:
                    break
        if rev_failed is not None and not any(s["revolutions"] == rev for s in solutions):
            infeasible.append(dict(revolutions=rev, reason=rev_failed))

    if not solutions:
        raise ValueError("No feasible Lambert transfer found within 0..max_revolutions")

    if v1_init is not None and v2_tgt is not None:
        ranking = "total_delta_v_mps"
        best = min(solutions, key=lambda s: s["total_delta_v_mps"])
    elif v1_init is not None:
        ranking = "departure_delta_v_mps"
        best = min(solutions, key=lambda s: s["departure_delta_v_mps"])
    else:
        ranking = "speed_v1_mps"
        best = min(solutions, key=lambda s: s["speed_v1_mps"])

    return _result(
        "lambert_transfer_scan",
        dict(
            mu_m3_s2=mu,
            r1_m=r1_vec.tolist(),
            r2_m=r2_vec.tolist(),
            time_s=tof,
            max_revolutions=max_revolutions,
            prograde=prograde,
            transfer_angle_rad=transfer_angle_rad,
            v1_initial_mps=v1_init.tolist() if v1_init is not None else None,
            v2_target_mps=v2_tgt.tolist() if v2_tgt is not None else None,
        ),
        dict(
            ranking=ranking,
            solution_count=len(solutions),
            best_solution=best,
            solutions=solutions,
            infeasible_revolutions=infeasible,
            limits=dict(
                two_body_vacuum=True,
                zero_thrust_coasting=True,
                impulsive_burns_only=True,
                max_revolutions_bound=10,
                max_revolutions_requested=max_revolutions,
            ),
        ),
    )


def catalog() -> Dict[str, Any]:
    return dict(
        notice="First-order design aids only. Not flight certification.",
        units="SI unless a field ends in _deg, _db, _dbw, _dbk or _db_hz; angles use radians.",
        tools=[dict(name=name, **meta) for name, meta in TOOLS.items()],
    )


FUNCTIONS = {
    "j2_rates": j2_rates,
    "sun_synchronous_inclination": sun_synchronous_inclination,
    "beta_angle": beta_angle,
    "eclipse_fraction": eclipse_fraction,
    "hohmann": hohmann,
    "bi_elliptic": bi_elliptic,
    "plane_change": plane_change,
    "rocket_equation": rocket_equation,
    "propellant_for_delta_v": propellant_for_delta_v,
    "slant_range": slant_range,
    "fspl": fspl,
    "link_budget": link_budget,
    "lambert": lambert,
    "lambert_multirev": lambert_multirev,
    "lambert_transfer_scan": lambert_transfer_scan,
}


def calculate(tool: str, payload: Mapping[str, Any]) -> Dict[str, Any]:
    if tool not in FUNCTIONS:
        raise ValueError("Unknown design tool")
    if not isinstance(payload, Mapping):
        raise ValueError("Design inputs must be an object")
    meta = TOOLS[tool]
    allowed = set(meta["inputs"]) | set(meta.get("optional", []))
    if set(payload) - allowed:
        raise ValueError("Unexpected design input field")
    return FUNCTIONS[tool](**dict(payload))
