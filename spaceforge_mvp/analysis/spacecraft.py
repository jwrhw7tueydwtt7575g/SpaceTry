"""Generic design assumptions, deliberately separate from game vehicle upgrades."""

import csv
import io
import json
import math
from dataclasses import asdict, dataclass

import numpy as np


@dataclass(frozen=True)
class Vehicle:
    dry: float = 100.0
    fuel: float = 25.0
    thrust: float = 250.0
    isp: float = 310.0
    inertia: tuple = ((20.0, 0.0, 0.0), (0.0, 25.0, 0.0), (0.0, 0.0, 30.0))
    engine_position: tuple = (0.0, 0.0, 0.0)
    direction: tuple = (1.0, 0.0, 0.0)
    rcs_position: tuple = (0.0, 0.2, 0.0)
    rcs_direction: tuple = (1.0, 0.0, 0.0)
    rcs_thrust: float = 0.1
    rcs_isp: float = 220.0
    min_impulse: float = 0.01
    wheel_inertia: float = 0.001
    wheel_max_rad_s: float = 500.0
    wheel_torque: float = 0.02
    drag_area: float = 1.0
    cd: float = 2.2
    srp_area: float = 1.5
    cr: float = 1.3
    solar_w: float = 180.0
    load_w: float = 75.0
    battery_wh: float = 300.0
    heat_capacity: float = 40000.0
    emissivity: float = 0.8
    radiator: float = 0.42
    heater_w: float = 10.0
    antenna_gain_db: float = 3.0
    gyro_sigma: float = 0.0
    gyro_bias: float = 0.0

    def __post_init__(self):
        for k, x in asdict(self).items():
            if k in (
                "direction",
                "engine_position",
                "inertia",
                "rcs_position",
                "rcs_direction",
            ):
                a = np.array(x)
                if (
                    a.shape != ((3, 3) if k == "inertia" else (3,))
                    or a.dtype.kind not in "ifu"
                    or not np.isfinite(a).all()
                    or abs(a).max() > 1e8
                ):
                    raise ValueError(k)
            elif (
                type(x) not in (float, int)
                or not math.isfinite(x)
                or not (
                    0 <= x <= 1e8
                    or k in ("gyro_bias", "antenna_gain_db")
                    and -100 <= x < 0
                )
            ):
                raise ValueError(k)
        a = np.array(self.inertia)
        if (
            not np.isclose(np.linalg.norm(self.rcs_direction), 1)
            or not np.allclose(a, a.T)
            or min(np.linalg.eigvalsh(a)) < 0.01
            or not np.isclose(np.linalg.norm(self.direction), 1)
        ):
            raise ValueError("Check inertia and unit direction")
        if (
            min(
                self.dry,
                self.rcs_isp,
                self.isp,
                self.heat_capacity,
                self.battery_wh,
                self.wheel_inertia,
            )
            <= 0
            or self.emissivity > 1
        ):
            raise ValueError("Invalid mass, propulsion or resource properties")


PRESETS = {
    "orbiter": Vehicle(),
    "cubesat": Vehicle(
        dry=10,
        fuel=1,
        thrust=0.25,
        isp=200,
        drag_area=0.05,
        srp_area=0.1,
        solar_w=25,
        load_w=12,
        battery_wh=40,
        radiator=0.06,
        heat_capacity=5000,
        inertia=((0.2, 0, 0), (0, 0.25, 0), (0, 0, 0.3)),
    ),
    "lander": Vehicle(
        dry=650,
        fuel=450,
        thrust=18000,
        isp=330,
        solar_w=700,
        load_w=400,
        battery_wh=1200,
        radiator=2,
        heat_capacity=200000,
    ),
    "launcher": Vehicle(
        dry=7500,
        fuel=99000,
        thrust=1700000,
        isp=350,
        drag_area=5,
        cd=0.5,
        srp_area=10,
        battery_wh=2000,
    ),
}


def load_vehicle(text, kind="json"):
    if len(text) > 16384:
        raise ValueError("Spacecraft file too large")
    if kind == "csv":
        values = {}
        for k, v in csv.reader(io.StringIO(text)):
            if k in values:
                raise ValueError("Duplicate property")
            values[k] = json.loads(v)
    elif kind == "json":
        values = json.loads(text)
    else:
        raise ValueError("Expected JSON or two-column CSV")
    if not isinstance(values, dict):
        raise ValueError("Expected object")
    try:
        return Vehicle(**values)
    except (TypeError, OverflowError) as e:
        raise ValueError("Invalid spacecraft fields") from e
