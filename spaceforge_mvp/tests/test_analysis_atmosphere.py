import math

import pytest

from spaceforge_mvp.analysis.atmosphere import (
    DefaultAtmosphere,
    ScaledAtmosphere,
    TabulatedAtmosphere,
)
from spaceforge_mvp.analysis.config import Config
from spaceforge_mvp.analysis.forces import density
from spaceforge_mvp.analysis.missions import simulate


class ZeroAtmosphere:
    def density(self, body, height_m):
        return 0.0


class NegativeAtmosphere:
    def density(self, body, height_m):
        return -1.0


def test_tabulated_and_scaled_atmosphere():
    table = TabulatedAtmosphere([(0.0, 1.2), (10000.0, 0.3), (20000.0, 0.0)], "earth")
    assert table.density("earth", 0.0) == pytest.approx(1.2)
    assert table.density("earth", -500.0) == pytest.approx(1.2)
    assert table.density("earth", 10000.0) == pytest.approx(0.3)
    # Log interpolation of 1.2 and 0.3 at the midpoint is geometric mean.
    assert table.density("earth", 5000.0) == pytest.approx(math.sqrt(1.2 * 0.3))
    assert table.density("earth", 20000.0) == 0.0
    assert table.density("earth", 50000.0) == 0.0
    with pytest.raises(ValueError):
        table.density("mars", 1000.0)
    linear = TabulatedAtmosphere([(0.0, 1.0), (1000.0, 0.0)], log_interp=False)
    assert linear.density("earth", 500.0) == pytest.approx(0.5)
    for rows in ([], [(0, 1)], [(0, 1), (0, 2)], [(0, -1), (10, 1)], [(0, 1), (10, 1e9)]):
        with pytest.raises(ValueError):
            TabulatedAtmosphere(rows)
    scaled = ScaledAtmosphere(table, 0.5)
    assert scaled.density("earth", 0.0) == pytest.approx(0.6)
    with pytest.raises(ValueError):
        ScaledAtmosphere(table, -1.0)
    assert DefaultAtmosphere().density("earth", 0.0) == pytest.approx(1.225)


def test_density_provider_and_simulation():
    assert density("earth", 0.0, ZeroAtmosphere()) == 0.0
    assert density("earth", 0.0) == pytest.approx(1.225)
    with pytest.raises(ValueError):
        density("earth", 0.0, NegativeAtmosphere())
    with pytest.raises(TypeError):
        density("earth", 0.0, object())
    config = Config(
        mission="descent",
        altitude_km=1.0,
        preset="lander",
        duration=1.0,
        step=0.1,
    )
    default = simulate(config)
    assert default["history"][0]["pressure_pa"] > 0
    pointed = simulate(config, atmosphere=ZeroAtmosphere())
    assert all(row["pressure_pa"] == 0.0 for row in pointed["history"])
    # The rocket still moves, so this checks only the atmosphere path.
    assert pointed["stats"]["accepted"] > 0
    # History density is caller-controlled and bounded.
    short = simulate(Config(duration=1.0, step=0.1), history_samples=5)
    assert 5 <= len(short["history"]) <= 7
    with pytest.raises(ValueError):
        simulate(Config(duration=1.0), history_samples=1)
    with pytest.raises(ValueError):
        simulate(Config(duration=1.0), history_samples=20001)
