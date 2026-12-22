import numpy as np

from .constants import G0
from .frames import rz, unit


def wheel_rate(craft, h, requested, dt):
    limit = craft.wheel_inertia * craft.wheel_max_rad_s
    return (
        np.clip(
            h + dt * np.clip(-requested, -craft.wheel_torque, craft.wheel_torque),
            -limit,
            limit,
        )
        - h
    ) / dt


def magnetic_torque(dipole, field):
    return np.cross(dipole, field)


def rcs(thrust, duty, dt, bit):
    """Pulse width modulator with a minimum delivered impulse."""
    if min(thrust, dt, bit) < 0 or not 0 <= duty <= 1:
        raise ValueError("Invalid pulse")
    impulse = thrust * duty * dt
    return impulse if impulse >= bit else 0.0


def engine(craft, gimbal, throttle):
    if abs(gimbal) > 0.2 or not 0 <= throttle <= 1:
        raise ValueError("Actuator envelope")
    f = craft.thrust * throttle * (rz(gimbal) @ unit(craft.direction))
    return f, np.cross(craft.engine_position, f), np.linalg.norm(f) / (G0 * craft.isp)


def jet(craft, duty, period):
    """Equivalent pulse-averaged body force, torque and flow for one PWM period."""
    impulse = rcs(craft.rcs_thrust, duty, period, craft.min_impulse)
    force = unit(craft.rcs_direction) * impulse / period
    return (
        force,
        np.cross(craft.rcs_position, force),
        impulse / (period * craft.rcs_isp * G0),
    )
