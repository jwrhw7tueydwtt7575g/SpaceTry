from dataclasses import dataclass, field

import numpy as np

from .frames import unit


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
