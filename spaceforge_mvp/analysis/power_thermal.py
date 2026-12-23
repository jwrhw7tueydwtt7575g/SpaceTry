"""Solar-array incidence, legacy single-node balance, and multi-node thermal network.

Units are SI (m, W, J, K, s) except stored electrical energy in Wh for the
legacy ``budget()`` entry point.

This is a lumped-parameter engineering aid only. It does not model 3D view
factors, MLI layers, contact-resistance uncertainty, orbital attitude-varying
albedo/IR geometry, battery thermal runaway or qualification margins.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Callable, Dict, Iterable, Mapping

import numpy as np

from .constants import AU, FLUX
from .frames import unit

STEFAN_BOLTZMANN = 5.670374419e-8
NOTICE = "Decision support only. Not flight certification or detailed thermal analysis."
THERMAL_ASSUMPTIONS = [
    "Lumped isothermal nodes with constant heat capacity, absorptivity and emissivity.",
    "Linear conductive links and optional gray-body radiative exchange coefficients.",
    "Constant reference solar flux 1361 W/m^2 at 1 AU scaled by (AU / distance)^2.",
    "Simplified scalar albedo and planetary IR inputs with constant node view factor.",
    "No MLI effective-emittance model, phase-change devices, heat pipes or uncertainty margins.",
]


def _num(value: Any, name: str, lo: float, hi: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite number")
    result = float(value)
    if not math.isfinite(result) or not lo <= result <= hi:
        raise ValueError(f"{name} must be in [{lo}, {hi}]")
    return result


def solar_incidence_factor(
    sun_vector_m: Any,
    panel_normal_inertial: Any,
    tracking: bool = False,
) -> float:
    """Return cos(incidence) clamped to [0, 1], or 1.0 for an ideal tracking array."""
    if type(tracking) is not bool:
        raise ValueError("tracking must be boolean")
    if tracking:
        return 1.0
    s = np.asarray(sun_vector_m, dtype=float)
    n = np.asarray(panel_normal_inertial, dtype=float)
    if s.shape != (3,) or n.shape != (3,) or not np.isfinite(s).all() or not np.isfinite(n).all():
        raise ValueError("sun_vector_m and panel_normal_inertial must be finite 3-vectors")
    return max(0.0, float(unit(s) @ unit(n)))


def budget(craft, temp, lit, distance, view, albedo=0.3, ir=237.0, incidence=1.0):
    """Legacy single-node balance returning (dWh/dt, dT/dt).

    ``incidence`` defaults to 1.0 (ideal Sun-tracking array) to keep existing
    callers unchanged.
    """
    inc = _num(incidence, "incidence", 0.0, 1.0)
    flux = (AU / distance) ** 2
    solar = craft.solar_w * flux * lit * inc
    heater = craft.heater_w if temp < 270 else 0.0
    load = craft.load_w + heater
    area = craft.radiator
    absorbed = area * (
        0.12 * FLUX * flux * lit * (1 + albedo * view) + craft.emissivity * ir * view
    )
    radiated = area * craft.emissivity * STEFAN_BOLTZMANN * np.clip(temp, 0, 2000) ** 4
    return (solar - load) / 3600, (absorbed + load - radiated) / craft.heat_capacity


@dataclass(frozen=True)
class ThermalNode:
    name: str
    heat_capacity_j_k: float
    radiator_area_m2: float
    absorptivity: float
    emissivity: float
    internal_w: float = 0.0
    heater_w: float = 0.0
    heater_on_k: float = 0.0
    min_temp_k: float = 0.0
    max_temp_k: float = 2000.0
    view_factor: float = 1.0
    solar_incidence: float = 1.0

    def __post_init__(self):
        if not isinstance(self.name, str) or not 1 <= len(self.name.strip()) <= 64:
            raise ValueError("Node name must be a non-empty string up to 64 chars")
        _num(self.heat_capacity_j_k, "heat_capacity_j_k", 1e-3, 1e10)
        _num(self.radiator_area_m2, "radiator_area_m2", 0.0, 1e6)
        _num(self.absorptivity, "absorptivity", 0.0, 1.0)
        _num(self.emissivity, "emissivity", 0.0, 1.0)
        _num(self.internal_w, "internal_w", 0.0, 1e8)
        _num(self.heater_w, "heater_w", 0.0, 1e8)
        _num(self.heater_on_k, "heater_on_k", 0.0, 2000.0)
        lo = _num(self.min_temp_k, "min_temp_k", 0.0, 2000.0)
        hi = _num(self.max_temp_k, "max_temp_k", 0.0, 2000.0)
        if hi <= lo:
            raise ValueError("max_temp_k must exceed min_temp_k")
        _num(self.view_factor, "view_factor", 0.0, 1.0)
        _num(self.solar_incidence, "solar_incidence", 0.0, 1.0)


@dataclass(frozen=True)
class ThermalLink:
    node_a: str
    node_b: str
    conductance_w_k: float = 0.0
    radiation_exchange_m2: float = 0.0

    def __post_init__(self):
        if self.node_a == self.node_b:
            raise ValueError("Thermal link cannot connect a node to itself")
        _num(self.conductance_w_k, "conductance_w_k", 0.0, 1e7)
        _num(self.radiation_exchange_m2, "radiation_exchange_m2", 0.0, 1e6)


def steady_state_temperature(
    node: ThermalNode,
    lit: float = 1.0,
    distance_m: float = AU,
    albedo: float = 0.3,
    ir_w_m2: float = 237.0,
) -> float:
    """Analytic isolated-node radiative equilibrium temperature (K)."""
    lit_v = _num(lit, "lit", 0.0, 1.0)
    dist = _num(distance_m, "distance_m", 1e6, 1e14)
    alb = _num(albedo, "albedo", 0.0, 1.0)
    ir = _num(ir_w_m2, "ir_w_m2", 0.0, 1e5)
    denom = node.radiator_area_m2 * node.emissivity * STEFAN_BOLTZMANN
    if denom <= 0.0:
        raise ValueError("Isolated steady-state temperature requires positive emissivity and radiator area")
    flux = (AU / dist) ** 2
    base_in = (
        node.radiator_area_m2
        * (
            node.absorptivity * FLUX * flux * lit_v * (node.solar_incidence + alb * node.view_factor)
            + node.emissivity * ir * node.view_factor
        )
        + node.internal_w
    )
    t_off = (base_in / denom) ** 0.25 if base_in > 0.0 else 0.0
    if node.heater_w > 0.0 and t_off < node.heater_on_k:
        t_on = ((base_in + node.heater_w) / denom) ** 0.25
        # If the heater would push equilibrium above threshold, pin at threshold.
        return float(min(t_on, node.heater_on_k))
    return float(t_off)


class ThermalNetwork:
    """Bounded lumped-parameter conductive + radiative thermal network."""

    def __init__(
        self,
        nodes: Iterable[ThermalNode],
        links: Iterable[ThermalLink] = (),
    ):
        node_list = list(nodes)
        link_list = list(links)
        if not 1 <= len(node_list) <= 32:
            raise ValueError("ThermalNetwork requires 1–32 nodes")
        if len(link_list) > 128:
            raise ValueError("ThermalNetwork allows at most 128 links")
        self.nodes = tuple(node_list)
        self.index: Dict[str, int] = {}
        for i, node in enumerate(self.nodes):
            if node.name in self.index:
                raise ValueError(f"Duplicate thermal node: {node.name}")
            self.index[node.name] = i
        for link in link_list:
            if link.node_a not in self.index or link.node_b not in self.index:
                raise ValueError("ThermalLink references unknown node")
        self.links = tuple(link_list)

    def derivative(
        self,
        temps_k: Any,
        lit: float = 1.0,
        distance_m: float = AU,
        albedo: float = 0.3,
        ir_w_m2: float = 237.0,
        extra_power_w: Mapping[str, float] | None = None,
    ) -> np.ndarray:
        """Compute dT/dt (K/s) for every node."""
        temps = np.asarray(temps_k, dtype=float)
        if temps.shape != (len(self.nodes),) or not np.isfinite(temps).all():
            raise ValueError("temps_k must be a finite vector matching node count")
        lit_v = _num(lit, "lit", 0.0, 1.0)
        dist = _num(distance_m, "distance_m", 1e6, 1e14)
        alb = _num(albedo, "albedo", 0.0, 1.0)
        ir = _num(ir_w_m2, "ir_w_m2", 0.0, 1e5)
        extra = extra_power_w or {}
        if set(extra) - set(self.index):
            raise ValueError("extra_power_w references unknown node")

        flux = (AU / dist) ** 2
        clipped = np.clip(temps, 0.0, 2000.0)
        t4 = clipped**4
        heat = np.zeros(len(self.nodes), dtype=float)
        for i, node in enumerate(self.nodes):
            area = node.radiator_area_m2
            heater = node.heater_w if temps[i] < node.heater_on_k else 0.0
            p_extra = _num(extra.get(node.name, 0.0), "extra_power_w", -1e8, 1e8)
            absorbed = area * (
                node.absorptivity
                * FLUX
                * flux
                * lit_v
                * (node.solar_incidence + alb * node.view_factor)
                + node.emissivity * ir * node.view_factor
            )
            radiated = area * node.emissivity * STEFAN_BOLTZMANN * t4[i]
            heat[i] = absorbed + node.internal_w + heater + p_extra - radiated

        for link in self.links:
            ia = self.index[link.node_a]
            ib = self.index[link.node_b]
            q_cond = link.conductance_w_k * (temps[ib] - temps[ia])
            q_rad = link.radiation_exchange_m2 * STEFAN_BOLTZMANN * (t4[ib] - t4[ia])
            flow = q_cond + q_rad
            heat[ia] += flow
            heat[ib] -= flow

        caps = np.array([n.heat_capacity_j_k for n in self.nodes], dtype=float)
        return heat / caps

    def simulate(
        self,
        initial_temps_k: Any,
        duration_s: float,
        dt_s: float,
        eclipse_fn: Callable[[float], float] | None = None,
        distance_m: float = AU,
        albedo: float = 0.3,
        ir_w_m2: float = 237.0,
    ) -> Dict[str, Any]:
        """Integrate the thermal network with bounded RK4 steps."""
        temps = np.asarray(initial_temps_k, dtype=float).copy()
        if temps.shape != (len(self.nodes),) or not np.isfinite(temps).all():
            raise ValueError("initial_temps_k must be a finite vector matching node count")
        if np.any((temps < 0.0) | (temps > 2000.0)):
            raise ValueError("initial_temps_k entries must be in [0, 2000] K")
        duration = _num(duration_s, "duration_s", 0.1, 172800.0)
        dt = _num(dt_s, "dt_s", 0.05, 600.0)
        steps = int(math.ceil(duration / dt))
        if steps > 5000:
            raise ValueError("Too many thermal integration steps (max 5000)")
        dist = _num(distance_m, "distance_m", 1e6, 1e14)
        alb = _num(albedo, "albedo", 0.0, 1.0)
        ir = _num(ir_w_m2, "ir_w_m2", 0.0, 1e5)

        def lit_at(t_s: float) -> float:
            if eclipse_fn is None:
                return 1.0
            return _num(eclipse_fn(t_s), "eclipse_fn", 0.0, 1.0)

        # Compute conservative sub-stepping for conductive coupling stiffness.
        min_cap = min(n.heat_capacity_j_k for n in self.nodes)
        max_cond = max((lk.conductance_w_k for lk in self.links), default=0.0)
        tau_min = min_cap / max_cond if max_cond > 0.0 else float("inf")
        substeps = 1 if tau_min == float("inf") else max(1, min(64, int(math.ceil(dt / (0.25 * tau_min)))))

        t = 0.0
        history = [dict(t=0.0, temps_k={n.name: float(temps[i]) for i, n in enumerate(self.nodes)}, lit=lit_at(0.0))]
        mins = temps.copy()
        maxs = temps.copy()
        for _ in range(steps):
            h_step = min(dt, duration - t)
            h = h_step / substeps
            for _ in range(substeps):
                k1 = self.derivative(temps, lit_at(t), dist, alb, ir)
                k2 = self.derivative(temps + 0.5 * h * k1, lit_at(t + 0.5 * h), dist, alb, ir)
                k3 = self.derivative(temps + 0.5 * h * k2, lit_at(t + 0.5 * h), dist, alb, ir)
                k4 = self.derivative(temps + h * k3, lit_at(t + h), dist, alb, ir)
                temps = temps + (h / 6.0) * (k1 + 2.0 * k2 + 2.0 * k3 + k4)
                if not np.isfinite(temps).all():
                    raise ValueError("Thermal integration diverged")
                t += h
                mins = np.minimum(mins, temps)
                maxs = np.maximum(maxs, temps)
            history.append(
                dict(
                    t=float(t),
                    temps_k={n.name: float(temps[i]) for i, n in enumerate(self.nodes)},
                    lit=lit_at(t),
                )
            )

        violations = []
        summary_nodes = {}
        for i, node in enumerate(self.nodes):
            lo, hi = float(mins[i]), float(maxs[i])
            if lo < node.min_temp_k:
                violations.append(dict(node=node.name, limit="min", value_k=lo, bound_k=node.min_temp_k))
            if hi > node.max_temp_k:
                violations.append(dict(node=node.name, limit="max", value_k=hi, bound_k=node.max_temp_k))
            summary_nodes[node.name] = dict(
                final_k=float(temps[i]),
                min_k=lo,
                max_k=hi,
                min_limit_k=node.min_temp_k,
                max_limit_k=node.max_temp_k,
            )
        return dict(
            nodes=summary_nodes,
            violations=violations,
            within_limits=not violations,
            substeps=substeps,
            history=history,
            assumptions=list(THERMAL_ASSUMPTIONS),
            notice=NOTICE,
        )
