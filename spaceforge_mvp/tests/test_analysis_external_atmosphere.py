import math
from datetime import datetime

import numpy as np
import pytest

from spaceforge_mvp.analysis.config import Config
from spaceforge_mvp.analysis.external_atmosphere import (
    ALTITUDE_MAX_M,
    NRLMSISE00Adapter,
    OptionalModelUnavailable,
    _call_nrlmsise00,
    _call_pymsis,
    available_external_models,
)
from spaceforge_mvp.analysis.forces import density
from spaceforge_mvp.analysis.missions import simulate


def _synthetic_evaluator(dt, height_m, lat_deg, lon_deg, f107a, f107, ap):
    # Synthetic exponential test double only — NOT claimed as NRLMSISE-00 output.
    return float(1.225 * math.exp(-height_m / 8500.0) * (1.0 + 0.001 * (ap - 12.0)))


def test_available_models_and_no_silent_fallback():
    status = available_external_models()
    assert set(status) == {"pymsis", "nrlmsise00"}
    for info in status.values():
        assert info["validated_by_spaceforge"] is False
        assert info["validity_altitude_m"] == [0.0, ALTITUDE_MAX_M]
        if not info["installed"]:
            assert info["version"] is None

    if not status["pymsis"]["installed"] and not status["nrlmsise00"]["installed"]:
        with pytest.raises(OptionalModelUnavailable):
            NRLMSISE00Adapter()
    if not status["nrlmsise00"]["installed"]:
        with pytest.raises(OptionalModelUnavailable):
            NRLMSISE00Adapter(backend="nrlmsise00")
    if not status["pymsis"]["installed"]:
        with pytest.raises(OptionalModelUnavailable):
            NRLMSISE00Adapter(backend="pymsis")


def test_adapter_contract_validation_and_simulation():
    adapter = NRLMSISE00Adapter(
        epoch="2025-01-01T00:00:00Z",
        lat_deg=12.5,
        lon_deg=-45.0,
        f107a=140.0,
        f107=145.0,
        ap=20.0,
        evaluator=_synthetic_evaluator,
        source_label="synthetic unit-test double",
    )
    meta = adapter.metadata()
    assert meta["validated_by_spaceforge"] is False
    assert meta["notice"].startswith("Decision support only.")
    assert meta["reference_epoch"] == "2025-01-01T00:00:00Z"
    assert meta["space_weather"] == {"f107a": 140.0, "f107": 145.0, "ap": 20.0}

    expected = _synthetic_evaluator(
        datetime(2025, 1, 1), 400_000.0, 12.5, -45.0, 140.0, 145.0, 20.0
    )
    assert adapter.density("earth", 400_000.0) == pytest.approx(expected)
    assert density("earth", 400_000.0, adapter) == pytest.approx(expected)
    assert adapter.density_at("2025-01-02T00:00:00Z", 400_000.0, 0.0, 0.0) == pytest.approx(expected)

    # Wire directly into simulate() with Earth LEO drag enabled.
    result = simulate(
        Config(mission="leo", altitude_km=400.0, duration=30.0, step=10.0, drag=True),
        atmosphere=adapter,
    )
    assert result["history"][0]["pressure_pa"] > 0.0

    # Strict validity bounds and error cases.
    with pytest.raises(ValueError):
        adapter.density("mars", 10_000.0)
    for bad_h in (-1.0, ALTITUDE_MAX_M + 1.0, float("nan"), float("inf"), True):
        with pytest.raises(ValueError):
            adapter.density("earth", bad_h)
    for bad_kwargs in (
        {"lat_deg": 91.0},
        {"lon_deg": -181.0},
        {"f107a": 10.0},
        {"f107": 500.0},
        {"ap": -1.0},
        {"epoch": "2025-01-01T00:00:00"},
        {"backend": "unknown"},
    ):
        with pytest.raises(ValueError):
            NRLMSISE00Adapter(**(bad_kwargs if "backend" in bad_kwargs else {**bad_kwargs, "evaluator": _synthetic_evaluator}))

    for bad_output in (-1e-12, float("nan"), float("inf"), "1.0", True):
        bad_adapter = NRLMSISE00Adapter(evaluator=lambda *_: bad_output)
        with pytest.raises(ValueError):
            bad_adapter.density("earth", 200_000.0)


def test_backend_unit_conversion_wrappers():
    # Unit-conversion contract test with fake module doubles (no external claim).
    class FakePymsis:
        def calculate(self, dates, lons, lats, alts, f107s, f107as, aps):
            assert float(alts[0]) == pytest.approx(400.0)
            return np.array([[[[3.5e-12, 1e14]]]])

    class FakeNrlmsise00:
        def msise_flat(self, dt, alt, lat, lon, f107a, f107, ap):
            assert alt == pytest.approx(400.0)
            return [0.0, 0.0, 0.0, 0.0, 0.0, 3.5e-15, 0.0, 0.0, 0.0, 0.0, 0.0]

    dt = datetime(2025, 1, 1)
    assert _call_pymsis(FakePymsis(), dt, 400_000.0, 0.0, 0.0, 150.0, 150.0, 12.0) == pytest.approx(3.5e-12)
    # 3.5e-15 g/cm^3 == 3.5e-12 kg/m^3
    assert _call_nrlmsise00(FakeNrlmsise00(), dt, 400_000.0, 0.0, 0.0, 150.0, 150.0, 12.0) == pytest.approx(3.5e-12)

    class BadPymsis:
        def calculate(self, *args, **kwargs):
            return np.array([])

    class BadNrlmsise00:
        def msise_flat(self, *args, **kwargs):
            return [1.0, 2.0]

    with pytest.raises(ValueError):
        _call_pymsis(BadPymsis(), dt, 400_000.0, 0.0, 0.0, 150.0, 150.0, 12.0)
    with pytest.raises(ValueError):
        _call_nrlmsise00(BadNrlmsise00(), dt, 400_000.0, 0.0, 0.0, 150.0, 150.0, 12.0)


@pytest.mark.skipif(
    not any(v["installed"] for v in available_external_models().values()),
    reason="Optional external atmosphere package (pymsis or nrlmsise00) is not installed",
)
def test_installed_external_atmosphere_smoke():
    adapter = NRLMSISE00Adapter(epoch="2025-01-01T00:00:00Z", lat_deg=0.0, lon_deg=0.0)
    rho = adapter.density("earth", 400_000.0)
    assert math.isfinite(rho) and rho > 0.0
