"""SI monopoles from JPL, Earth zonals from NASA GMAT EGM96."""

from dataclasses import dataclass
from math import sqrt, tau

from spaceforge_mvp.mission.bodies import BODIES

SOURCES = {
    "power": "https://www.nasa.gov/smallsat-institute/sst-soa/power-subsystems/",
    "thermal": "https://www.nasa.gov/smallsat-institute/sst-soa/thermal-control/",
    "sun_radius": "https://nssdc.gsfc.nasa.gov/planetary/factsheet/sunfact.html",
    "mars_orbit": "https://ssd.jpl.nasa.gov/planets/approx_pos.html",
    "wilson": "https://www.itl.nist.gov/div898/handbook/prc/section2/prc241.htm",
    "mu": "https://ssd.jpl.nasa.gov/astro_par.html",
    "planets": "https://ssd.jpl.nasa.gov/planets/phys_par.html",
    "satellites": "https://ssd.jpl.nasa.gov/sats/phys_par/sep.html",
    "zonals": "https://raw.githubusercontent.com/nasa/GMAT/main/application/data/gravity/earth/EGM96.cof",
    "moon_zonals": "https://raw.githubusercontent.com/nasa/GMAT/main/application/data/gravity/luna/LP165P.cof",
    "mars_zonals": "https://raw.githubusercontent.com/nasa/GMAT/main/application/data/gravity/mars/Mars50c.cof",
    "time": "https://naif.jpl.nasa.gov/pub/naif/generic_kernels/lsk/naif0012.tls",
    "leaps": "https://datacenter.iers.org/data/html/bulletinc-072.html",
    "gmst": "https://aa.usno.navy.mil/faq/GAST",
    "sun": "https://aa.usno.navy.mil/faq/sun_approx",
    "moon": "https://www.aa.quae.nl/en/reken/hemelpositie.html",
    "density": "https://www.pdas.com/bigtables.html",
    "drag": "https://www1.grc.nasa.gov/beginners-guide-to-aeronautics/drag-equation/",
    "rocket": "https://www1.grc.nasa.gov/beginners-guide-to-aeronautics/ideal-rocket-equation/",
    "gnc": "https://www.nasa.gov/smallsat-institute/sst-soa/guidance-navigation-and-control/",
    "integrator": "https://doi.org/10.1016/0771-050X(80)90013-3",
    "j2_rate": "https://ai-solutions.com/_freeflyeruniversityguide/j2_perturbation.htm",
    "oracle": "https://naif.jpl.nasa.gov/pub/naif/toolkit_docs/FORTRAN/spicelib/prop2b.html",
    "ephemeris": "https://naif.jpl.nasa.gov/pub/naif/generic_kernels/spk/planets/",
    "external_fixture": "Operator-supplied independent full-force fixture; see full_force.py metadata and SHA-256",
    "design": "https://science.nasa.gov/learn/basics-of-space-flight/chapter3-3/",
    "link": "https://www.itu.int/rec/R-REC-P.525/en",
    "assumption": "Engineering assumption (unverified). See docs/analysis_core.md.",
}
AU = 149597870700.0
G0 = 9.80665
FLUX = 1361.0
C = 299792458.0
GMST = (18.697375, 24.065709824279)
C0 = (
    -4.84165371736e-4,
    9.57254173792e-7,
    5.39873863789e-7,
    6.8532347563e-8,
    -1.49957994714e-7,
)
ZONAL_C0 = {
    "earth": C0,
    "moon": (
        -9.08901807506e-5,
        -3.20359140030e-6,
        3.19730957172e-6,
        -2.15703820682e-7,
        3.76578061866e-6,
    ),
    "mars": (
        -8.75919760273e-4,
        -1.19340679166e-5,
        5.15052493229e-6,
        -1.82402897065e-6,
        1.45665966143e-6,
    ),
}


def zonals(key):
    return tuple(-sqrt(2 * n + 1) * c for n, c in enumerate(ZONAL_C0[key], 2))


@dataclass(frozen=True)
class Body:
    mu: float
    radius: float
    spin: float
    flattening: float
    reference_radius: float
    zonals: tuple = ()


# GMAT reference radii are for the multipole expansion, not contact.
BODIES_3D = {
    k: Body(b.mu_m3_s2, b.radius_m, tau / (86400 * days), f, ref, zonals(k))
    for k, (days, f, ref) in {
        "earth": (0.99726968, 1 / 298.257223563, 6378136.3),
        "moon": (27.321661, 0, 1738000.0),
        "mars": (1.02595676, 1 - 3376200 / 3396190, 3394200.0),
    }.items()
    for b in (BODIES[k],)
}
BODIES_3D["sun"] = Body(
    1.32712440041279419e20, 695700000.0, tau / (25.38 * 86400), 0, 695700000.0
)
