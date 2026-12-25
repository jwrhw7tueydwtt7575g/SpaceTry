"""Composable accelerations with explicit evidence identifiers."""

from math import cos, radians, sin, sqrt, tau
from typing import NamedTuple, Protocol

import numpy as np

from spaceforge_mvp.mission.bodies import BODIES, earth_density

from ..constants import AU, BODIES_3D, FLUX, C
from ..frames import unit


class Contribution(NamedTuple):
    acceleration: np.ndarray
    source: str


class ForceModel(Protocol):
    def __call__(
        self, t: float, r: np.ndarray, v: np.ndarray, mass: float
    ) -> Contribution: ...


class EphemerisProvider(Protocol):
    def position(self, target: str, center: str, days: float) -> np.ndarray: ...


def gravity(r, body, degree=0, coeff=None):
    d = np.linalg.norm(r)
    if d == 0:
        raise ValueError("Gravity singularity")
    u = r / d
    z = u[2]
    a = -body.mu / d**2 * u
    js = body.zonals if coeff is None else coeff
    if degree not in (0, *range(2, len(js) + 2)):
        raise ValueError("Zonals unavailable")
    p0, p1, dp0, dp1 = 1.0, z, 0.0, 1.0
    for n in range(2, degree + 1):
        p = ((2 * n - 1) * z * p1 - (n - 1) * p0) / n
        dp = ((2 * n - 1) * (p1 + z * dp1) - (n - 1) * dp0) / n
        a += (
            body.mu
            / d**2
            * js[n - 2]
            * (body.reference_radius / d) ** n
            * (((n + 1) * p + z * dp) * u - np.array([0, 0, dp]))
        )
        p0, p1, dp0, dp1 = p1, p, dp1, dp
    source = "mu"
    if degree:
        source = (
            "user_gfc"
            if coeff is not None
            else {
                6378136.3: "zonals",
                1738000.0: "moon_zonals",
                3394200.0: "mars_zonals",
            }[body.reference_radius]
        )
    return Contribution(a, source)


def gfc(text):
    """Restricted static EGM96-compatible ICGEM input. Never opens a client path."""
    if len(text) > 262144 or not text.isascii():
        raise ValueError("Invalid GFC size/encoding")
    hdr = {}
    values = {}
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
        n, m = map(int, fields[1:3])
        data = [float(x.replace("D", "E")) for x in fields[3:]]
        if (
            not 0 <= m <= n <= 360
            or not np.isfinite(data).all()
            or (n, m) in values
            or abs(data[0]) > 1.01
            or (m == 0 and data[1] != 0)
        ):
            raise ValueError("Invalid coefficient")
        values[n, m] = data[0]
    norm = hdr.get("norm")
    if (
        norm not in ("fully_normalized", "unnormalized")
        or not abs(float(hdr.get("radius", "0")) - 6378136.3) <= 1
        or not 3.985e14 < float(hdr.get("earth_gravity_constant", "0")) < 3.987e14
        or any((n, 0) not in values for n in range(2, 7))
    ):
        raise ValueError("Need Earth radius, GM, normalization and degrees 2–6")
    return tuple(
        -values[n, 0] * (sqrt(2 * n + 1) if norm == "fully_normalized" else 1)
        for n in range(2, 7)
    )


class Analytic:
    """Low-order geocentric series and circular Mars approximation."""

    def position(self, target, center, days):
        d = days
        eps = radians(23.439 - 0.00000036 * d)

        def vec(lon_rad, lat_rad, radius):
            x = radius * cos(lat_rad) * cos(lon_rad)
            y = radius * cos(lat_rad) * sin(lon_rad)
            z = radius * sin(lat_rad)
            return np.array(
                [x, y * cos(eps) - z * sin(eps), y * sin(eps) + z * cos(eps)]
            )

        def geo(name):
            if name == "earth":
                return np.zeros(3)
            if name == "moon":
                m = radians(134.963 + 13.064993 * d)
                return vec(
                    radians(218.316 + 13.176396 * d + 6.289 * sin(m)),
                    radians(5.128 * sin(radians(93.272 + 13.229350 * d))),
                    (385001 - 20905 * cos(m)) * 1000,
                )
            g = radians(357.529 + 0.98560028 * d)
            sun = vec(
                radians(280.459 + 0.98564736 * d + 1.915 * sin(g) + 0.020 * sin(2 * g)),
                0,
                AU * (1.00014 - 0.01671 * cos(g) - 0.00014 * cos(2 * g)),
            )
            if name == "sun":
                return sun
            if name == "mars":
                return sun + vec(radians(355.45) + tau * d / 686.98, 0, 1.52371 * AU)
            raise ValueError("Unsupported ephemeris")

        return geo(target) - geo(center)


def third(r, s, mu):
    return Contribution(
        mu * ((s - r) / np.linalg.norm(s - r) ** 3 - s / np.linalg.norm(s) ** 3),
        "ephemeris",
    )


def density(key, h, provider=None):
    """Return atmospheric density, optionally from an operator-supplied provider.

    A provider exposes ``density(body_key, height_m) -> kg/m^3``. Its output is
    checked for finite nonnegative values so a broken model cannot silently
    corrupt a propagation.
    """
    if provider is not None:
        fn = getattr(provider, "density", None)
        if not callable(fn):
            raise TypeError("Atmosphere provider must define density(body, height_m)")
        value = float(fn(key, float(h)))
        if not np.isfinite(value) or value < 0:
            raise ValueError("Atmosphere provider returned an invalid density")
        return value
    if key == "earth":
        return earth_density(h)
    b = BODIES[key]
    return (
        0.0
        if h > b.atmosphere_cutoff_m or not b.atmosphere_rho0
        else b.atmosphere_rho0 * np.exp(-max(h, 0) / b.atmosphere_scale_height_m)
    )


def air(r, v, body):
    return v - np.array([-body.spin * r[1], body.spin * r[0], 0.0])


def drag(relative, rho, area_mass):
    return Contribution(
        -0.5 * rho * area_mass * np.linalg.norm(relative) * relative, "drag"
    )


def shadow(r, s, radius):
    """Negative inside the cylindrical umbra."""
    u = unit(s)
    return max(r @ u, np.linalg.norm(r - u * (r @ u)) - radius)


def solar_discs(r, s, radius):
    """Apparent angular radii of Sun and body, and separation of their centers."""
    to_sun = s - r
    a = np.arcsin(min(1., BODIES_3D["sun"].radius / np.linalg.norm(to_sun)))
    b = np.arcsin(min(1., radius / np.linalg.norm(r)))
    d = np.arccos(np.clip(-unit(r) @ unit(to_sun), -1., 1.))
    return a, b, d


def illumination(r, s, radius):
    """Visible fraction for uniform circular apparent discs, no limb darkening."""
    a,b,d = solar_discs(r,s,radius)
    if d >= a+b:
        return 1.
    if d <= abs(a-b):
        return max(0., 1.-(b/a)**2)
    x = (d*d+a*a-b*b)/(2*d)
    area = (a*a*np.arccos(np.clip(x/a,-1,1)) +
            b*b*np.arccos(np.clip((d-x)/b,-1,1)) - d*sqrt(max(0., a*a-x*x)))
    return float(np.clip(1.-area/(np.pi*a*a),0.,1.))


def radiation(r, s, radius, area_mass, conical=False):
    delta = r - s
    if conical:
        return Contribution(illumination(r,s,radius) * FLUX/C * area_mass * AU**2 *
                            delta/np.linalg.norm(delta)**3, "assumption")
    return Contribution(
        np.zeros(3)
        if shadow(r, s, radius) < 0
        else FLUX / C * area_mass * AU**2 * delta / np.linalg.norm(delta) ** 3,
        "assumption",
    )


def magnetic(r, body, equator=3.12e-5):
    u = unit(r)
    return (
        equator
        * (body.radius / np.linalg.norm(r)) ** 3
        * (3 * u[2] * u - [0.0, 0.0, 1.0])
    )


def total(models, t, r, v, mass):
    parts = [f(t, r, v, mass) for f in models]
    return sum((p.acceleration for p in parts), np.zeros(3)), [p.source for p in parts]


def perturbations(
    key,
    degree,
    drag_area,
    srp_area,
    third_bodies,
    days,
    scale=1.0,
    provider=None,
    coeff=None,
    atmosphere=None,
    conical=False,
    density_fn=None,
):
    b = BODIES_3D[key]
    ep = provider or Analytic()
    models = [lambda t, r, v, m: gravity(r, b, degree, coeff)]
    if drag_area:
        models.append(
            lambda t, r, v, m: drag(
                air(r, v, b),
                (density_fn(t,r) if density_fn else density(key, np.linalg.norm(r) - b.radius, atmosphere)) * scale,
                drag_area / m,
            )
        )
    if srp_area:
        models.append(
            lambda t, r, v, m: radiation(
                r, ep.position("sun", key, days + t / 86400), b.radius, srp_area / m, conical
            )
        )
    if third_bodies:
        # Mars-centered dynamics includes the Sun and Earth. Earth's Moon is
        # not a Mars satellite and must not be substituted as a third body.
        names = {
            "earth": ("sun", "moon"),
            "moon": ("sun", "earth"),
            "mars": ("sun", "earth"),
        }[key]
        for name in names:
            models.append(
                lambda t, r, v, m, name=name: third(
                    r, ep.position(name, key, days + t / 86400), BODIES_3D[name].mu
                )
            )
    return models
