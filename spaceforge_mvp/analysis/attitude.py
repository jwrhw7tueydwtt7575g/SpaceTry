import numpy as np

from .frames import multiply


def derivative(q, w, h, inertia, external, hdot):
    """Euler's equation including wheel momentum h in the body frame."""
    return multiply(q, (0, *w)) * 0.5, np.linalg.solve(
        inertia, external - hdot - np.cross(w, inertia @ w + h)
    )
