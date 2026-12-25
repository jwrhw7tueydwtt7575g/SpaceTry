"""Pluggable atmospheric density models.

The built-in SpaceForge model is the 5 km USSA table for Earth and an
exponential approximation for Mars. Operators can supply a custom object with
``density(body, height_m)`` to ``simulate(..., atmosphere=provider)`` after
checking the provider's own validation evidence. This interface does not imply
that an external model is validated by SpaceForge.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Callable, Iterable, Protocol

import numpy as np


class AtmosphereProvider(Protocol):
    def density(self, body: str, height_m: float) -> float: ...


@dataclass(frozen=True)
class SpaceWeather:
    """Solar and geomagnetic driver indices for dynamic thermosphere providers.

    ``f107`` / ``f107a`` are 10.7 cm solar radio flux (sfu); ``ap`` is daily
    geomagnetic index (nT-equivalent scale, >= 0).
    """

    f107: float = 150.0
    f107a: float = 150.0
    ap: float = 15.0

    def __post_init__(self) -> None:
        for name, lo, hi in (
            ("f107", 0.0, 1000.0),
            ("f107a", 0.0, 1000.0),
            ("ap", 0.0, 400.0),
        ):
            val = getattr(self, name)
            if (
                isinstance(val, bool)
                or not isinstance(val, (int, float))
                or not math.isfinite(val)
                or not lo <= float(val) <= hi
            ):
                raise ValueError(f"{name} must be finite in [{lo}, {hi}]")


class DynamicAtmosphereProvider(Protocol):
    """Epoch-, position-, and space-weather-aware atmosphere provider contract.

    Intended for external thermosphere models (e.g., NRLMSIS 2.0, JB2008,
    DTM-2020). SpaceForge does not bundle or validate those external models.
    """

    def density_at(
        self,
        body: str,
        r_ecef_m: Iterable[float],
        epoch_utc: str,
        weather: SpaceWeather | None = None,
    ) -> float: ...


class DynamicAdapterBridge:
    """Adapt a legacy height-only ``AtmosphereProvider`` to ``DynamicAtmosphereProvider``."""

    def __init__(self, base: AtmosphereProvider | None = None):
        self.base = base or DefaultAtmosphere()

    def density_at(
        self,
        body: str,
        r_ecef_m: Iterable[float],
        epoch_utc: str,
        weather: SpaceWeather | None = None,
    ) -> float:
        from .constants import BODIES_3D
        from .earth_orientation import ecef_to_geodetic
        from .frames import utc

        utc(epoch_utc)  # validate UTC format and range
        if weather is not None and not isinstance(weather, SpaceWeather):
            raise TypeError("weather must be a SpaceWeather instance or None")
        arr = np.asarray(list(r_ecef_m), dtype=float)
        if arr.shape != (3,) or not np.isfinite(arr).all():
            raise ValueError("r_ecef_m must be a finite 3-vector")
        if body == "earth":
            _, _, height_m = ecef_to_geodetic(arr)
        elif body in BODIES_3D:
            height_m = float(np.linalg.norm(arr)) - BODIES_3D[body].radius
        else:
            raise ValueError("Unknown body key")
        rho = float(self.base.density(body, height_m))
        if not math.isfinite(rho) or rho < 0.0:
            raise ValueError("Atmosphere provider returned invalid density")
        return rho


class DefaultAtmosphere:
    """The repository's built-in USSA Earth table and Mars exponential model."""

    def density(self, body: str, height_m: float) -> float:
        from .forces import density as built_in

        return built_in(body, height_m)


class TabulatedAtmosphere:
    """Log-interpolated density table with bounded, validated rows.

    Rows are (height_m, density_kg_m3) pairs in strictly increasing height.
    Density is log-interpolated inside the table, held at the first row below
    its lower edge, and returns zero above the highest row. Set ``log_interp``
    to False for linear interpolation. Only the configured body key is
    accepted; use ``body='*'`` for an intentionally body-agnostic table.
    """

    def __init__(
        self,
        rows: Iterable[tuple[float, float]],
        body: str = "earth",
        log_interp: bool = True,
    ):
        if body not in ("earth", "moon", "mars", "*"):
            raise ValueError("Unknown body key")
        pairs = []
        for row in rows:
            try:
                height, rho = row
            except (TypeError, ValueError):
                raise ValueError("Each row must be (height_m, density_kg_m3)") from None
            if (
                isinstance(height, bool)
                or isinstance(rho, bool)
                or not isinstance(height, (int, float))
                or not isinstance(rho, (int, float))
            ):
                raise ValueError("Table values must be numbers")
            height = float(height)
            rho = float(rho)
            if (
                not math.isfinite(height)
                or not math.isfinite(rho)
                or rho < 0
                or rho > 1e6
                or not -1e6 <= height <= 1e8
            ):
                raise ValueError("Invalid atmosphere table value")
            pairs.append((height, rho))
        if not 2 <= len(pairs) <= 4000:
            raise ValueError("Atmosphere table needs 2–4000 rows")
        if any(b[0] <= a[0] for a, b in zip(pairs, pairs[1:])):
            raise ValueError("Atmosphere heights must strictly increase")
        self.body = body
        self.log_interp = bool(log_interp)
        self.heights = np.array([p[0] for p in pairs], dtype=float)
        self.rhos = np.array([p[1] for p in pairs], dtype=float)

    def density(self, body: str, height_m: float) -> float:
        if self.body != "*" and body != self.body:
            raise ValueError(f"Table is for {self.body}, requested {body}")
        if height_m <= self.heights[0]:
            return float(self.rhos[0])
        if height_m >= self.heights[-1]:
            return 0.0
        index = int(np.searchsorted(self.heights, height_m, side="right") - 1)
        index = max(0, min(len(self.heights) - 2, index))
        h0, h1 = float(self.heights[index]), float(self.heights[index + 1])
        r0, r1 = float(self.rhos[index]), float(self.rhos[index + 1])
        fraction = (height_m - h0) / (h1 - h0)
        if self.log_interp and r0 > 0 and r1 > 0:
            return float(math.exp(math.log(r0) + fraction * (math.log(r1) - math.log(r0))))
        return float(r0 + fraction * (r1 - r0))


class ScaledAtmosphere:
    """Scale an existing provider by a positive multiplier or callable factor."""

    def __init__(
        self,
        base: AtmosphereProvider | None = None,
        factor: float | Callable[[str, float], float] = 1.0,
    ):
        if not callable(factor) and (
            isinstance(factor, bool)
            or not isinstance(factor, (int, float))
            or not math.isfinite(factor)
            or factor < 0
        ):
            raise ValueError("factor must be a nonnegative number or callable")
        self.base = base or DefaultAtmosphere()
        self.factor = factor

    def density(self, body: str, height_m: float) -> float:
        scale = self.factor(body, height_m) if callable(self.factor) else self.factor
        if not math.isfinite(scale) or scale < 0:
            raise ValueError("Scaled atmosphere produced an invalid factor")
        return float(self.base.density(body, height_m) * scale)
