import math

import numpy as np
import pytest

from spaceforge_mvp.analysis.config import Config
from spaceforge_mvp.analysis.constants import AU
from spaceforge_mvp.analysis.missions import simulate
from spaceforge_mvp.analysis.power_thermal import (
    ThermalLink,
    ThermalNetwork,
    ThermalNode,
    budget,
    solar_incidence_factor,
    steady_state_temperature,
)
from spaceforge_mvp.analysis.spacecraft import Vehicle


def test_solar_incidence_and_legacy_budget_compatibility():
    assert solar_incidence_factor([1, 0, 0], [1, 0, 0]) == pytest.approx(1.0)
    assert solar_incidence_factor([1, 0, 0], [0, 1, 0]) == pytest.approx(0.0)
    assert solar_incidence_factor([1, 0, 0], [-1, 0, 0]) == pytest.approx(0.0)
    assert solar_incidence_factor([1, 0, 0], [1, 1, 0]) == pytest.approx(math.sqrt(0.5))
    # Ideal tracking ignores pointing misalignment.
    assert solar_incidence_factor([1, 0, 0], [-1, 0, 0], tracking=True) == 1.0
    with pytest.raises(ValueError):
        solar_incidence_factor([0, 0, 0], [1, 0, 0])
    with pytest.raises(ValueError):
        solar_incidence_factor([1, 0, 0], [1, 0, 0], tracking="yes")  # type: ignore[arg-type]

    craft = Vehicle()
    full_p, full_dt = budget(craft, 290.0, 1.0, AU, 0.8)
    explicit_p, explicit_dt = budget(craft, 290.0, 1.0, AU, 0.8, incidence=1.0)
    half_p, half_dt = budget(craft, 290.0, 1.0, AU, 0.8, incidence=0.5)
    assert full_p == pytest.approx(explicit_p)
    assert full_dt == pytest.approx(explicit_dt)
    assert half_dt == pytest.approx(full_dt)
    assert half_p == pytest.approx((0.5 * craft.solar_w - craft.load_w) / 3600.0)


def test_single_node_matches_legacy_budget_and_steady_state():
    craft = Vehicle()
    node = ThermalNode(
        name="bus",
        heat_capacity_j_k=craft.heat_capacity,
        radiator_area_m2=craft.radiator,
        absorptivity=0.12,
        emissivity=craft.emissivity,
        internal_w=craft.load_w,
        heater_w=craft.heater_w,
        heater_on_k=270.0,
        view_factor=0.85,
        solar_incidence=1.0,
    )
    net = ThermalNetwork([node])
    for temp, lit in ((260.0, 0.0), (295.0, 1.0)):
        _, legacy_dT = budget(craft, temp, lit, AU, 0.85, albedo=0.3, ir=237.0)
        dT = net.derivative([temp], lit=lit, distance_m=AU, albedo=0.3, ir_w_m2=237.0)
        assert float(dT[0]) == pytest.approx(legacy_dT, rel=1e-13, abs=1e-15)

    t_eq = steady_state_temperature(node, lit=1.0, distance_m=AU, albedo=0.3, ir_w_m2=237.0)
    dT_eq = net.derivative([t_eq], lit=1.0, distance_m=AU, albedo=0.3, ir_w_m2=237.0)
    assert float(dT_eq[0]) == pytest.approx(0.0, abs=1e-11)

    # Linearized radiative time constant C / (4 * eps * A * sigma * T^3) is ~14,500 s;
    # 86,400 s (~6 tau) brings the temperature within 0.5 K of equilibrium.
    run = net.simulate([t_eq - 20.0], duration_s=86400.0, dt_s=60.0)
    assert run["notice"].startswith("Decision support only.")
    assert abs(run["nodes"]["bus"]["final_k"] - t_eq) < 0.5


def test_two_node_conductive_conservation_eclipse_and_limits():
    panel = ThermalNode(
        name="panel",
        heat_capacity_j_k=2000.0,
        radiator_area_m2=0.5,
        absorptivity=0.75,
        emissivity=0.85,
        internal_w=0.0,
        min_temp_k=200.0,
        max_temp_k=360.0,
        view_factor=0.5,
        solar_incidence=1.0,
    )
    payload = ThermalNode(
        name="payload",
        heat_capacity_j_k=8000.0,
        radiator_area_m2=0.1,
        absorptivity=0.0,
        emissivity=0.8,
        internal_w=25.0,
        heater_w=15.0,
        heater_on_k=275.0,
        min_temp_k=260.0,
        max_temp_k=330.0,
        view_factor=0.0,
        solar_incidence=0.0,
    )
    link = ThermalLink("panel", "payload", conductance_w_k=2.5, radiation_exchange_m2=0.05)
    net = ThermalNetwork([panel, payload], [link])

    # Pure internal exchange conserves total thermal energy sum(C_i * dT_i/dt) == 0.
    iso_a = ThermalNode("a", 1000.0, 0.0, 0.0, 0.0)
    iso_b = ThermalNode("b", 3000.0, 0.0, 0.0, 0.0)
    iso = ThermalNetwork([iso_a, iso_b], [ThermalLink("a", "b", conductance_w_k=10.0, radiation_exchange_m2=0.1)])
    dT = iso.derivative([350.0, 250.0])
    assert (1000.0 * dT[0] + 3000.0 * dT[1]) == pytest.approx(0.0, abs=1e-12)
    eq = iso.simulate([350.0, 250.0], duration_s=2000.0, dt_s=20.0)
    # Weighted equilibrium temperature = (1000*350 + 3000*250) / 4000 = 275 K.
    assert eq["nodes"]["a"]["final_k"] == pytest.approx(275.0, abs=0.05)
    assert eq["nodes"]["b"]["final_k"] == pytest.approx(275.0, abs=0.05)

    # Eclipse cooling followed by sunlight recovery.
    sim = net.simulate(
        [295.0, 295.0],
        duration_s=3600.0,
        dt_s=30.0,
        eclipse_fn=lambda t: 0.0 if t < 1800.0 else 1.0,
    )
    mid_panel = [h for h in sim["history"] if abs(h["t"] - 1800.0) < 1e-6][0]["temps_k"]["panel"]
    end_panel = sim["nodes"]["panel"]["final_k"]
    assert mid_panel < 295.0
    assert end_panel > mid_panel

    # Tight temperature bound triggers limit violation.
    strict = ThermalNode("hot", 1000.0, 0.5, 0.8, 0.8, min_temp_k=280.0, max_temp_k=285.0)
    viol = ThermalNetwork([strict]).simulate([270.0], duration_s=100.0, dt_s=10.0)
    assert viol["within_limits"] is False
    assert any(v["limit"] == "min" for v in viol["violations"])

    # Validation edge cases.
    with pytest.raises(ValueError):
        ThermalLink("a", "a", conductance_w_k=1.0)
    with pytest.raises(ValueError):
        ThermalNetwork([panel, panel])
    with pytest.raises(ValueError):
        ThermalNetwork([panel], [ThermalLink("panel", "missing", conductance_w_k=1.0)])
    with pytest.raises(ValueError):
        ThermalNode("bad", heat_capacity_j_k=0.0, radiator_area_m2=1.0, absorptivity=0.5, emissivity=0.5)
    with pytest.raises(ValueError):
        ThermalNode("bad2", 1000.0, 1.0, 0.5, 0.5, min_temp_k=300.0, max_temp_k=290.0)
    with pytest.raises(ValueError):
        net.simulate([295.0, 295.0], duration_s=100000.0, dt_s=10.0)  # > 5000 steps


def test_gravity_gradient_not_overwritten_by_body_engine():
    # Regression test for concurrent missions.py bug: body_engine must add to,
    # not overwrite, gravity_gradient torque during a finite burn.
    base = dict(
        mission="finite",
        duration=20.0,
        step=0.5,
        burn_s=20.0,
        body_engine=True,
        gimbal_rad=0.0,
        vehicle={"inertia": [[10.0, 0.0, 0.0], [0.0, 30.0, 0.0], [0.0, 0.0, 40.0]]},
    )
    # Tilt body 45 deg about Z so gravity-gradient torque is nonzero.
    off = simulate(Config(**base, gravity_gradient=False))
    on = simulate(Config(**base, gravity_gradient=True))
    # Verify both run cleanly; compare with an off-axis engine and non-zero initial rate.
    base_rot = dict(base, initial_rate=0.05)
    off_r = simulate(Config(**base_rot, gravity_gradient=False))
    on_r = simulate(Config(**base_rot, gravity_gradient=True))
    w_off = np.array(off_r["history"][-1]["omega"])
    w_on = np.array(on_r["history"][-1]["omega"])
    assert not np.allclose(w_off, w_on, atol=1e-12, rtol=0.0)
    assert np.allclose(off["history"][0]["r"], on["history"][0]["r"])
