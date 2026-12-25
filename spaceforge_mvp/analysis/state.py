from dataclasses import dataclass, field

import numpy as np

from .frames import unit

# Physical-unit absolute-tolerance floors for mixed error control:
# scale_i = atol_i + rtol * max(|y_i|, |y_{n+1,i}|).
# Order must stay synchronized with State.vector().
STATE_ATOL = np.array(
    [
        1e-3,
        1e-3,
        1e-3,  # position (m) — 1 mm floor
        1e-6,
        1e-6,
        1e-6,  # velocity (m/s) — 1 um/s floor
        1e-9,
        1e-9,
        1e-9,
        1e-9,  # quaternion (dimensionless)
        1e-9,
        1e-9,
        1e-9,  # body angular rate (rad/s)
        1e-9,
        1e-9,
        1e-9,  # wheel angular momentum (N m s)
        1e-6,  # fuel mass (kg)
        1e-6,  # battery energy (Wh)
        1e-6,  # temperature (K)
    ],
    dtype=float,
)
ORBIT_ATOL = np.array([1e-3, 1e-3, 1e-3, 1e-6, 1e-6, 1e-6], dtype=float)
ATTITUDE_ATOL = np.array([1e-9, 1e-9, 1e-9, 1e-9, 1e-9, 1e-9, 1e-9], dtype=float)


@dataclass
class State:
    position: np.ndarray
    velocity: np.ndarray
    dry: float
    fuel: float
    attitude: tuple = (1.0, 0, 0, 0)
    rate: tuple = (0.0, 0, 0)
    wheels: np.ndarray = field(default_factory=lambda: np.zeros(3))
    battery_wh: float = 100.0
    temperature_k: float = 290.0

    def vector(self):
        x = np.r_[
            self.position,
            self.velocity,
            unit(self.attitude),
            self.rate,
            self.wheels,
            self.fuel,
            self.battery_wh,
            self.temperature_k,
        ]
        if (
            x.shape != (19,)
            or not np.isfinite(x).all()
            or not np.isfinite(self.dry)
            or self.dry <= 0
            or self.fuel < 0
        ):
            raise ValueError("Invalid state")
        return x
