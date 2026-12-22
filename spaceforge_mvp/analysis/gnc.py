import numpy as np

from .frames import unit


def control(obs, inertia):
    if obs["imu"] is None:
        return "safe", np.zeros(3)
    w = obs["imu"]
    if obs["star"] is None or np.linalg.norm(w) > 0.05:
        return "detumble", -inertia @ w * 0.15
    q = obs["star"]
    return "hold", -inertia @ (0.2 * w + 0.02 * np.sign(q[0]) * q[1:])


def guidance(kind, t, x, b, craft, target, burn):
    """Ideal thrust-vector steering independent of the bus for guided profiles."""
    r = x[:3]
    v = x[3:6]
    up = unit(r)
    alt = np.linalg.norm(r) - b.radius
    east = unit(np.cross([0, 0, 1], up))
    mass = craft.dry + max(0, x[16])
    if kind == "launch":
        pitch = np.pi * 0.5 * min(1, max(0, (t - 5) / 145))
        return craft.thrust * (np.cos(pitch) * up + np.sin(pitch) * east)
    if kind == "descent":
        desired = -min(150.0, 1.0 + max(0, alt) * 0.09)
        return up * np.clip(
            mass * (b.mu / np.linalg.norm(r) ** 2 + (desired - v @ up) * 0.8),
            0,
            craft.thrust,
        )
    if kind in ("dock", "stationkeeping"):
        p, u = target(t)
        delta = p - r
        requested = mass * (u - v + delta / max(12, np.linalg.norm(delta) / 0.5)) * 0.6
        return requested * min(1, craft.thrust / max(1e-10, np.linalg.norm(requested)))
    if kind in ("finite", "insertion") and burn:
        return unit(v) * craft.thrust * (-1 if kind == "insertion" else 1)
    return np.zeros(3)
