"""Runtime independent of the API validation framework."""

from dataclasses import asdict, dataclass, field
from datetime import timedelta

from .forces import gfc
from .frames import LEAPS, UTC_END_YEAR, utc
from .spacecraft import PRESETS, Vehicle

KINDS = (
    "leo",
    "meo",
    "geo",
    "orbit",
    "impulse",
    "finite",
    "insertion",
    "stationkeeping",
    "conjunction",
    "descent",
    "dock",
    "launch",
    "sil",
)
VARIABLES = (
    "position_m",
    "speed_mps",
    "dry",
    "fuel",
    "thrust",
    "isp",
    "cd",
    "cr",
    "density",
    "gyro_bias",
)


@dataclass(frozen=True)
class Config:
    version: int = 1
    mission: str = "leo"
    body: str = "earth"
    preset: str = "orbiter"
    vehicle: dict = field(default_factory=dict)
    epoch: str = "2025-01-01T00:00:00Z"
    duration: float = 600.0
    step: float = 30.0
    tolerance: float = 1e-8
    solver: str = "adaptive"
    altitude_km: float = 400.0
    inclination: float = 51.6
    eccentricity: float = 0.0
    degree: int = 0
    gravity_file: str = ""
    drag: bool = False
    srp: bool = False
    third_body: bool = False
    adcs: bool = False
    gravity_gradient: bool = False
    body_engine: bool = False
    gimbal_rad: float = 0.0
    burn_s: float = 10.0
    delta_v: float = 50.0
    stage_s: float = 0.0
    drop_kg: float = 0.0
    station_lat: float = 0.0
    station_lon: float = 0.0
    miss_m: float = 200.0
    min_separation: float = 100.0
    rcs_duty: float = 0.0
    dipole_am2: float = 0.0
    equator_t: float = 3.12e-5
    albedo: float = 0.3
    ir_w_m2: float = 237.0
    altitude_event_km: float = 0.0
    initial_rate: float = 0.0
    seed: int = 1
    samples: int = 0
    dispersions: dict = field(default_factory=dict)
    distribution: str = "normal"
    sensor_fault: float = 0.0
    actuator_fault: float = 0.0
    hazard: float = 0.0
    studio_hash: str = ""

    def __post_init__(self):
        limits = dict(
            rcs_duty=(0, 1),
            dipole_am2=(-10, 10),
            equator_t=(0, 0.001),
            albedo=(0, 1),
            ir_w_m2=(0, 1000),
            altitude_event_km=(0, 100000),
            gimbal_rad=(-0.2, 0.2),
            version=(1, 2),
            duration=(0.1, 172800),
            step=(0.05, 120),
            tolerance=(1e-11, 1e-3),
            altitude_km=(0.01, 100000),
            inclination=(0, 180),
            eccentricity=(0, 0.8),
            degree=(0, 6),
            burn_s=(0, 10000),
            delta_v=(-3000, 3000),
            stage_s=(0, 172800),
            drop_kg=(0, 1e6),
            station_lat=(-90, 90),
            station_lon=(-180, 180),
            miss_m=(0, 1e6),
            min_separation=(0, 1e6),
            initial_rate=(-0.5, 0.5),
            seed=(0, 2**32 - 1),
            samples=(0, 128),
            sensor_fault=(0, 1),
            actuator_fault=(0, 1),
            hazard=(0, 1),
        )
        for k, (lo, hi) in limits.items():
            v = getattr(self, k)
            if type(v) not in (float, int) or not lo <= v <= hi:
                raise ValueError("Out of range: " + k)
        for k in ("samples", "degree", "seed", "version"):
            if type(getattr(self, k)) is not int:
                raise ValueError(k)
        for k in (
            "body_engine",
            "adcs",
            "gravity_gradient",
            "drag",
            "srp",
            "third_body",
        ):
            if type(getattr(self, k)) is not bool:
                raise ValueError(k)
        if (
            self.mission not in KINDS
            or self.body not in ("earth", "moon", "mars")
            or self.preset not in PRESETS
            or self.solver not in ("adaptive", "rk4", "dop853")
            or self.distribution not in ("normal", "uniform", "lhs")
        ):
            raise ValueError("Invalid scenario")
        if (
            self.body != "earth"
            and (self.gravity_file or self.mission in ("leo", "meo", "geo"))
            or self.degree == 1
        ):
            raise ValueError("Unsupported body or degree")
        if self.dipole_am2 and self.body != "earth":
            raise ValueError("Dipole available on Earth only")
        if self.body_engine and self.mission != "finite":
            raise ValueError("Body thrust requires finite burn")
        if not isinstance(self.gravity_file, str) or not isinstance(
            self.studio_hash, str
        ):
            raise ValueError("Expected text")
        if self.gravity_file:
            if not self.degree:
                raise ValueError("Select gravity degree")
            gfc(self.gravity_file)
        start = utc(self.epoch)
        stop = start + timedelta(seconds=self.duration)
        if self.version == 2:
            if self.body != "earth" or stop.year >= 2030 or self.equator_t != 3.12e-5:
                raise ValueError("Profile 2 requires Earth before 2030 and no dipole override")
            if (self.dipole_am2 or self.adcs or self.mission == "sil") and self.duration * (1+self.samples+2*len(self.dispersions)) > 3600:
                raise ValueError("Reduce IGRF campaign to 3600 simulated seconds")
        if any(start < date <= stop for date, _ in LEAPS):
            raise ValueError("Split propagation at leap-second boundaries")
        if stop.year > UTC_END_YEAR:
            raise ValueError("UTC coverage limit exceeded")
        if self.studio_hash and (
            len(self.studio_hash) != 64
            or set(self.studio_hash) - set("0123456789abcdef")
        ):
            raise ValueError("Invalid source hash")
        if not isinstance(self.dispersions, dict) or any(
            k not in VARIABLES
            or type(v) not in (float, int)
            or not 0
            < v
            <= dict(position_m=10000, speed_mps=500, gyro_bias=0.05).get(k, 0.3)
            for k, v in self.dispersions.items()
        ):
            raise ValueError("Invalid uncertainty")
        if not isinstance(self.vehicle, dict):
            raise ValueError("Vehicle must be an object")
        if (
            self.drop_kg >= self.craft().dry * (1 - 3 * self.dispersions.get("dry", 0))
            or bool(self.stage_s) != bool(self.drop_kg)
            or self.stage_s > self.duration
        ):
            raise ValueError("Invalid separation")
        if (
            self.duration
            / self.max_step()
            * (1 + self.samples + 2 * len(self.dispersions))
            > 120000
        ):
            raise ValueError("Reduce duration or samples")

    def max_step(self):
        cap = (
            1
            if self.rcs_duty
            or self.dipole_am2
            or self.body_engine
            or self.adcs
            or self.mission in ("sil", "launch", "descent", "dock", "stationkeeping")
            or self.initial_rate
            else 120
        )
        return min(self.step, cap)

    def craft(self):
        return Vehicle(**{**asdict(PRESETS[self.preset]), **self.vehicle})
