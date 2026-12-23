import numpy as np

from .frames import matrix, multiply


def derivative(q, w, h, inertia, external, hdot):
    """Euler's equation including wheel momentum h in the body frame."""
    return multiply(q, (0, *w)) * 0.5, np.linalg.solve(
        inertia, external - hdot - np.cross(w, inertia @ w + h)
    )


def gravity_gradient(r, q, inertia, mu):
    """Body-frame gravity-gradient torque 3 mu / r^3 * n x (I n).

    ``n`` is the unit nadir direction in body coordinates. The torque is zero
    when a principal inertia axis is aligned with the local vertical and tends
    to align the minimum-inertia axis with the radial direction.
    """
    r = np.asarray(r, dtype=float)
    distance = float(np.linalg.norm(r))
    if not np.isfinite(distance) or distance <= 0:
        raise ValueError("Gravity-gradient geometry requires a nonzero position")
    n = matrix(q).T @ (r / distance)
    return 3.0 * mu / distance**3 * np.cross(n, inertia @ n)
