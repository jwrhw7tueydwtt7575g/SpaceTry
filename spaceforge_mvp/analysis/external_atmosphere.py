"""Optional, dependency-isolated external atmosphere adapter (NRLMSISE-00).

Built-in SpaceForge propagation continues to use ``DefaultAtmosphere`` (5 km
USSA table to 100 km for Earth, exponential for Mars). This module exposes an
opt-in adapter for operator-installed ``pymsis`` or ``nrlmsise00`` packages
without adding any hard dependency or silently falling back when absent.

SpaceForge does not ship, bundle, calibrate or independently validate these
external models. Operators must record the installed package version, space
weather data source and independent validation evidence before relying on
results.
"""

from __future__ import annotations

import importlib
import importlib.metadata
import importlib.util
import math
from datetime import datetime
from typing import Any, Callable, Dict

import numpy as np

from .frames import utc

NOTICE = "Decision support only. Not flight certification."
SUPPORTED_BACKENDS = ("pymsis", "nrlmsise00")
ALTITUDE_MIN_M = 0.0
ALTITUDE_MAX_M = 1_000_000.0
F107_MIN = 40.0
F107_MAX = 400.0
AP_MIN = 0.0
AP_MAX = 400.0


class OptionalModelUnavailable(RuntimeError):
    """Raised when an optional external atmosphere backend is not installed."""


def _num(value: Any, name: str, lo: float, hi: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite number")
    result = float(value)
    if not math.isfinite(result) or not lo <= result <= hi:
        raise ValueError(f"{name} must be in [{lo}, {hi}]")
    return result


def _package_version(name: str) -> str | None:
    if importlib.util.find_spec(name) is None:
        return None
    try:
        return importlib.metadata.version(name)
    except importlib.metadata.PackageNotFoundError:
        return "installed-unknown-version"


def available_external_models() -> Dict[str, Dict[str, Any]]:
    """Report which optional external atmosphere packages are installed."""
    return {
        name: dict(
            installed=(ver := _package_version(name)) is not None,
            version=ver,
            model="NRLMSISE-00 (empirical Earth thermosphere/exosphere)",
            validity_altitude_m=[ALTITUDE_MIN_M, ALTITUDE_MAX_M],
            validated_by_spaceforge=False,
        )
        for name in SUPPORTED_BACKENDS
    }


def _call_pymsis(
    mod: Any,
    dt_utc: datetime,
    height_m: float,
    lat_deg: float,
    lon_deg: float,
    f107a: float,
    f107: float,
    ap: float,
) -> float:
    # pymsis expects UTC datetime64, km altitude, and returns total mass density
    # in kg/m^3 at index 0 along the last axis.
    dates = np.array([np.datetime64(dt_utc.replace(tzinfo=None))])
    raw = mod.calculate(
        dates,
        np.array([lon_deg], dtype=float),
        np.array([lat_deg], dtype=float),
        np.array([height_m / 1000.0], dtype=float),
        f107s=np.array([f107], dtype=float),
        f107as=np.array([f107a], dtype=float),
        aps=np.array([[ap] * 7], dtype=float),
    )
    arr = np.asarray(raw, dtype=float)
    if arr.size < 1 or arr.ndim < 1:
        raise ValueError("pymsis returned an unexpected array shape")
    return float(arr.reshape(-1, arr.shape[-1])[0, 0])


def _call_nrlmsise00(
    mod: Any,
    dt_utc: datetime,
    height_m: float,
    lat_deg: float,
    lon_deg: float,
    f107a: float,
    f107: float,
    ap: float,
) -> float:
    # nrlmsise00.msise_flat returns [He, O, N2, O2, Ar, rho_g_cm3, ...] in g/cm^3.
    raw = mod.msise_flat(
        dt_utc.replace(tzinfo=None),
        height_m / 1000.0,
        lat_deg,
        lon_deg,
        f107a,
        f107,
        ap,
    )
    arr = np.asarray(raw, dtype=float)
    if arr.ndim != 1 or arr.size < 6:
        raise ValueError("nrlmsise00 returned an unexpected result shape")
    return float(arr[5] * 1000.0)  # g/cm^3 -> kg/m^3


Evaluator = Callable[[datetime, float, float, float, float, float, float], float]


class NRLMSISE00Adapter:
    """Adapter implementing ``AtmosphereProvider`` for NRLMSISE-00 backends.

    When called through ``density(body, height_m)``, the configured reference
    ``epoch``, ``lat_deg``, ``lon_deg`` and space-weather indices (``f107a``,
    ``f107``, ``ap``) are held constant. This omits diurnal, latitudinal and
    temporal variation along an orbit and must be treated accordingly. Use
    ``density_at(...)`` for point-wise spatio-temporal queries.

    No silent fallback exists: if ``backend`` is not installed and no custom
    ``evaluator`` is provided, ``OptionalModelUnavailable`` is raised.
    """

    def __init__(
        self,
        epoch: str = "2025-01-01T00:00:00Z",
        lat_deg: float = 0.0,
        lon_deg: float = 0.0,
        f107a: float = 150.0,
        f107: float = 150.0,
        ap: float = 12.0,
        backend: str = "auto",
        evaluator: Evaluator | None = None,
        source_label: str = "",
    ):
        self.epoch = epoch
        self._dt = utc(epoch)
        self.lat_deg = _num(lat_deg, "lat_deg", -90.0, 90.0)
        self.lon_deg = _num(lon_deg, "lon_deg", -180.0, 180.0)
        self.f107a = _num(f107a, "f107a", F107_MIN, F107_MAX)
        self.f107 = _num(f107, "f107", F107_MIN, F107_MAX)
        self.ap = _num(ap, "ap", AP_MIN, AP_MAX)
        if not isinstance(source_label, str) or len(source_label) > 200:
            raise ValueError("source_label must be a string up to 200 characters")
        if evaluator is not None:
            if not callable(evaluator):
                raise ValueError("evaluator must be callable")
            self.backend = "custom_evaluator"
            self.version: str | None = None
            self._evaluator = evaluator
            self.source_label = source_label or "operator-supplied evaluator (unvalidated)"
        else:
            if backend not in ("auto", *SUPPORTED_BACKENDS):
                raise ValueError("backend must be 'auto', 'pymsis' or 'nrlmsise00'")
            chosen = None
            if backend == "auto":
                for name in SUPPORTED_BACKENDS:
                    if importlib.util.find_spec(name) is not None:
                        chosen = name
                        break
            elif importlib.util.find_spec(backend) is not None:
                chosen = backend
            if chosen is None:
                requested = "pymsis or nrlmsise00" if backend == "auto" else backend
                raise OptionalModelUnavailable(
                    f"Optional external atmosphere backend ({requested}) is not installed. "
                    "Install it explicitly (e.g. `pip install nrlmsise00` or `pip install pymsis`). "
                    "SpaceForge does not silently fall back to the built-in 100 km USSA table."
                )
            mod = importlib.import_module(chosen)
            self.backend = chosen
            self.version = _package_version(chosen)
            if chosen == "pymsis":
                self._evaluator = lambda dt, h, lat, lon, fa, f, apv: _call_pymsis(
                    mod, dt, h, lat, lon, fa, f, apv
                )
            else:
                self._evaluator = lambda dt, h, lat, lon, fa, f, apv: _call_nrlmsise00(
                    mod, dt, h, lat, lon, fa, f, apv
                )
            self.source_label = source_label or f"external package {chosen} ({self.version})"

    def _checked_density(self, value: Any) -> float:
        if isinstance(value, bool) or not isinstance(value, (int, float, np.floating, np.integer)):
            raise ValueError("External atmosphere returned a non-numeric density")
        rho = float(value)
        if not math.isfinite(rho) or rho < 0.0 or rho > 1e6:
            raise ValueError("External atmosphere returned an invalid density")
        return rho

    def density_at(
        self,
        epoch: str,
        height_m: float,
        lat_deg: float,
        lon_deg: float,
    ) -> float:
        """Query total mass density (kg/m^3) for Earth at one UTC epoch and location."""
        dt = utc(epoch)
        h = _num(height_m, "height_m", ALTITUDE_MIN_M, ALTITUDE_MAX_M)
        lat = _num(lat_deg, "lat_deg", -90.0, 90.0)
        lon = _num(lon_deg, "lon_deg", -180.0, 180.0)
        raw = self._evaluator(dt, h, lat, lon, self.f107a, self.f107, self.ap)
        return self._checked_density(raw)

    def density(self, body: str, height_m: float) -> float:
        """AtmosphereProvider entry point using fixed reference epoch and location."""
        if body != "earth":
            raise ValueError(f"NRLMSISE-00 supports Earth only, requested {body}")
        h = _num(height_m, "height_m", ALTITUDE_MIN_M, ALTITUDE_MAX_M)
        raw = self._evaluator(
            self._dt,
            h,
            self.lat_deg,
            self.lon_deg,
            self.f107a,
            self.f107,
            self.ap,
        )
        return self._checked_density(raw)

    def metadata(self) -> Dict[str, Any]:
        """Return explicit provenance, validity limits and uncertainty caveats."""
        return dict(
            model="NRLMSISE-00" if self.backend != "custom_evaluator" else "custom_evaluator",
            backend=self.backend,
            version=self.version,
            source=self.source_label,
            body="earth",
            reference_epoch=self.epoch,
            reference_lat_deg=self.lat_deg,
            reference_lon_deg=self.lon_deg,
            space_weather=dict(f107a=self.f107a, f107=self.f107, ap=self.ap),
            validity_altitude_m=[ALTITUDE_MIN_M, ALTITUDE_MAX_M],
            interface_limitation=(
                "When invoked via density(body, height_m), epoch/latitude/longitude "
                "and space-weather indices remain fixed rather than varying along the orbit."
            ),
            uncertainty_note=(
                "Empirical thermospheric density models carry substantial uncertainty "
                "(often tens of percent, larger during geomagnetic storms) and require "
                "validated F10.7/Ap inputs."
            ),
            validated_by_spaceforge=False,
            notice=NOTICE,
        )


class DynamicNRLMSISE00:
    """UTC and WGS-84 position at each evaluation. Optional weather callback."""

    def __init__(self, adapter: NRLMSISE00Adapter):
        self.adapter = adapter

    def density_at(self, body, r_ecef_m, epoch_utc, weather=None):
        from .atmosphere import SpaceWeather
        from .earth_orientation import ecef_to_geodetic

        if body != "earth":
            raise ValueError("NRLMSISE-00 requires Earth")
        lat, lon, height = ecef_to_geodetic(r_ecef_m)
        a = self.adapter
        if weather is None:
            return a.density_at(epoch_utc, height, lat, lon)
        if not isinstance(weather, SpaceWeather):
            raise ValueError("Expected SpaceWeather")
        height = _num(height, "height_m", ALTITUDE_MIN_M, ALTITUDE_MAX_M)
        return a._checked_density(a._evaluator(utc(epoch_utc), height, lat, lon,
                                               weather.f107a, weather.f107, weather.ap))
