"""Planar station approach in the station's rotating orbital frame.

The studio uses horizontal (along track), vertical (radial). The shared CW
propagator orders those axes radial first. A docking vehicle holds its nose
toward the port and uses independent translation thrusters.
"""
from __future__ import annotations

import math
import numpy as np
from spaceforge_mvp.core.cw_dynamics import cw_stm_matrices

CAPTURE_M = 0.5
MAX_SPEED = 0.1
AUTHORITY = 0.1
START = (-20.0, 1.8)


def transition(mu, radius, dt):
    phi, gamma = cw_stm_matrices(dt, math.sqrt(mu / radius**3))
    order = [1, 0, 4, 3]
    return phi[np.ix_(order, order)], gamma[np.ix_(order, [1, 0])]


def first_contact(before, after):
    """Intersect the swept relative segment with the port's capture circle."""
    move = after - before
    a = float(move @ move)
    b = float(before @ move)
    c = float(before @ before) - CAPTURE_M**2
    if c <= 0:
        return 0.
    if a == 0 or b >= 0 or b*b < a*c:
        return None
    alpha = (-b - math.sqrt(b*b - a*c)) / a
    return alpha if 0 <= alpha <= 1 else None


def guidance(pos, velocity, cruise=.46, glide_time=11., gain=.65, lateral=1.):
    """Slow the closing speed as range falls, steering out lateral error."""
    distance = math.hypot(*pos)
    target = -pos * min(cruise / max(distance, .001), 1. / glide_time)
    target[1] *= lateral
    correction = gain * (target - velocity)
    return np.clip(correction / AUTHORITY, -1., 1.)
