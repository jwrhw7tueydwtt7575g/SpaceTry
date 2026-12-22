"""Physical bodies and rocket specifications for the mission simulator.

All values are SI units (metres, kilograms, newtons, seconds).  The flight is
simulated in a two-dimensional orbital plane around a spherical central body;
the browser renders that plane in full 3D.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Tuple


@dataclass(frozen=True)
class BodySpec:
    key: str
    name: str
    radius_m: float
    mu_m3_s2: float
    atmosphere_rho0: float
    atmosphere_scale_height_m: float
    atmosphere_cutoff_m: float
    color: str
    default_orbit_alt_km: float
    default_landing_alt_km: float
    default_landing_offset_km: float
    default_descent_mps: float
    gravity: float = 9.80665

    @property
    def escape_speed(self) -> float:
        import math

        return math.sqrt(2.0 * self.mu_m3_s2 / self.radius_m)

    def circular_speed(self, altitude_m: float) -> float:
        import math

        return math.sqrt(self.mu_m3_s2 / (self.radius_m + max(0.0, altitude_m)))


BODIES: Dict[str, BodySpec] = {
    "earth": BodySpec(
        key="earth",
        name="Earth",
        radius_m=6_371_000.0,
        mu_m3_s2=3.986004418e14,
        atmosphere_rho0=1.225,
        atmosphere_scale_height_m=8500.0,
        atmosphere_cutoff_m=100_000.0,
        color="#2f6fd6",
        default_orbit_alt_km=200.0,
        default_landing_alt_km=12.0,
        default_landing_offset_km=3.0,
        default_descent_mps=120.0,
    ),
    "moon": BodySpec(
        key="moon",
        name="Moon",
        radius_m=1_737_400.0,
        mu_m3_s2=4.9048695e12,
        atmosphere_rho0=0.0,
        atmosphere_scale_height_m=1.0,
        atmosphere_cutoff_m=0.0,
        color="#b9bec9",
        default_orbit_alt_km=100.0,
        default_landing_alt_km=8.0,
        default_landing_offset_km=2.5,
        default_descent_mps=90.0,
        gravity=1.62,
    ),
    "mars": BodySpec(
        key="mars",
        name="Mars",
        radius_m=3_389_500.0,
        mu_m3_s2=4.282837e13,
        atmosphere_rho0=0.020,
        atmosphere_scale_height_m=11_100.0,
        atmosphere_cutoff_m=120_000.0,
        color="#c1442e",
        default_orbit_alt_km=150.0,
        default_landing_alt_km=12.0,
        default_landing_offset_km=3.0,
        default_descent_mps=130.0,
        gravity=3.72076,
    ),
}


@dataclass(frozen=True)
class StageSpec:
    dry_mass_kg: float
    fuel_capacity_kg: float
    thrust_n: float
    exhaust_velocity_mps: float


@dataclass(frozen=True)
class RocketSpec:
    key: str
    name: str
    description: str
    stages: Tuple[StageSpec, ...]
    drag_area_m2: float
    length_m: float
    diameter_m: float

    @property
    def stage_count(self) -> int:
        return len(self.stages)

    @property
    def dry_mass_kg(self) -> float:
        return sum(stage.dry_mass_kg for stage in self.stages)

    @property
    def fuel_capacity_kg(self) -> float:
        return sum(stage.fuel_capacity_kg for stage in self.stages)

    def delta_v_mps(self, payload_kg: float, fuel_pct: float = 100.0, fuel_capacity_mult: float = 1.0) -> float:
        """Ideal delta-v with the given payload and propellant fill (no losses)."""
        import math

        total = 0.0
        for index, stage in enumerate(self.stages):
            fuel = stage.fuel_capacity_kg * (fuel_pct / 100.0) * fuel_capacity_mult
            upper_dry = sum(s.dry_mass_kg for s in self.stages[index + 1 :])
            upper_fuel = sum(
                s.fuel_capacity_kg * (fuel_pct / 100.0) * fuel_capacity_mult
                for s in self.stages[index + 1 :]
            )
            start = stage.dry_mass_kg + fuel + upper_dry + upper_fuel + payload_kg
            end = stage.dry_mass_kg + upper_dry + upper_fuel + payload_kg
            if end > 0.0 and start > end:
                total += stage.exhaust_velocity_mps * math.log(start / end)
        return total


ROCKETS: Dict[str, RocketSpec] = {
    "light": RocketSpec(
        key="light",
        name="Kestrel Light",
        description="Single-stage light rocket. Cheap and simple, good for landings and small hops.",
        stages=(
            StageSpec(dry_mass_kg=1_500.0, fuel_capacity_kg=6_500.0, thrust_n=150_000.0, exhaust_velocity_mps=3_400.0),
        ),
        drag_area_m2=2.5,
        length_m=18.0,
        diameter_m=2.2,
    ),
    "medium": RocketSpec(
        key="medium",
        name="Falcon Medium",
        description="Two-stage medium rocket. Enough power to reach orbit from Earth.",
        stages=(
            StageSpec(dry_mass_kg=5_000.0, fuel_capacity_kg=75_000.0, thrust_n=1_700_000.0, exhaust_velocity_mps=3_400.0),
            StageSpec(dry_mass_kg=2_500.0, fuel_capacity_kg=24_000.0, thrust_n=350_000.0, exhaust_velocity_mps=4_000.0),
        ),
        drag_area_m2=5.0,
        length_m=42.0,
        diameter_m=3.7,
    ),
    "heavy": RocketSpec(
        key="heavy",
        name="Titan Heavy",
        description="Three-stage heavy rocket. Lots of margin for long missions and hostile hazards.",
        stages=(
            StageSpec(dry_mass_kg=9_000.0, fuel_capacity_kg=115_000.0, thrust_n=2_900_000.0, exhaust_velocity_mps=3_150.0),
            StageSpec(dry_mass_kg=4_500.0, fuel_capacity_kg=32_000.0, thrust_n=700_000.0, exhaust_velocity_mps=3_500.0),
            StageSpec(dry_mass_kg=2_000.0, fuel_capacity_kg=11_000.0, thrust_n=160_000.0, exhaust_velocity_mps=3_800.0),
        ),
        drag_area_m2=8.0,
        length_m=58.0,
        diameter_m=5.0,
    ),
}

ASTEROID_RADII_M: Dict[str, float] = {
    "small": 25.0,
    "medium": 55.0,
    "large": 110.0,
}
