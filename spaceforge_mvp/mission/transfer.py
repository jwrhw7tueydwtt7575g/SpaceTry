"""Coplanar Hohmann departure estimates and patched-conic arrival conditions."""
import math
from .bodies import BODIES

AU=149597870700.
MARS_AU=1.52371034
SUN_MU=1.32712440041279419e20
MOON_DISTANCE=384400000.
SOLAR_PRESSURE=1361./299792458.

def transfer(body,altitude):
    """Idealized departure at 200 km Earth parking orbit. See docs/physics_validation.md."""
    earth=BODIES["earth"]
    parking=earth.radius_m+200000
    if body.key=="moon":
        mu,r1,r2=earth.mu_m3_s2,parking,MOON_DISTANCE
    elif body.key=="mars":
        mu,r1,r2=SUN_MU,AU,MARS_AU*AU
    else:
        raise ValueError("Transfer target must be the Moon or Mars")
    a=(r1+r2)/2
    departure=math.sqrt(mu*(2/r1-1/a))-math.sqrt(mu/r1)
    excess=math.sqrt(mu/r2)-math.sqrt(mu*(2/r2-1/a))
    if body.key=="mars":
        circular=earth.circular_speed(200000)
        departure=math.sqrt(departure**2+2*circular**2)-circular
    return dict(departure_mps=departure,coast_days=math.pi*math.sqrt(a**3/mu)/86400,
                excess_mps=excess,arrival_mps=math.sqrt(excess**2+2*body.circular_speed(altitude)**2))

def pressure_acceleration(body,diameter,mass):
    """Perfect absorption with a projected circular area, continuous illumination."""
    distance=MARS_AU if body.key=="mars" else 1.
    return SOLAR_PRESSURE*math.pi*(diameter/2)**2/(mass*distance**2)
