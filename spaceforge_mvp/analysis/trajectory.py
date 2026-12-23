"""Bounded finite-burn trajectory optimizer for two-body orbit raising.

The optimizer searches one velocity-aligned finite burn duration so that the
final specific orbital energy matches the energy of an ideal impulsive velocity
addition at the initial state. It is a teaching/design heuristic, not a general
trajectory optimizer or flight-qualified guidance tool.
"""

from __future__ import annotations

import math
from dataclasses import replace
from typing import Any, Dict, Mapping

import numpy as np

from .config import Config
from .constants import BODIES_3D, G0
from .frames import elements
from .missions import launch_state, simulate

NOTICE = "Decision support only. Not flight certification or trajectory optimization qualification."
ASSUMPTIONS = [
    "Two-body point-mass gravity only; drag, SRP, third bodies, zonal gravity and attitude control are disabled.",
    "Thrust is aligned with the instantaneous velocity direction by the existing finite-burn guidance profile.",
    "Target is the specific orbital energy of an ideal instantaneous velocity increment applied along the initial velocity at the initial radius.",
    "Equivalent delta-v is derived from final specific orbital energy relative to the initial radius; it is not a substitute for mission targeting.",
    "Burn duration is searched by deterministic bisection within the configured duration; no fuel-reserve optimization or multi-burn planning is performed.",
]


def _finite(value: Any, name: str, lo: float, hi: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite number")
    result = float(value)
    if not math.isfinite(result) or not lo <= result <= hi:
        raise ValueError(f"{name} must be in [{lo}, {hi}]")
    return result


def _validate_config(c: Config) -> None:
    if c.mission != "finite":
        raise ValueError("Finite-burn optimizer requires mission='finite'")
    if c.degree != 0 or c.gravity_file:
        raise ValueError("Finite-burn optimizer supports point-mass gravity only")
    if c.drag or c.srp or c.third_body:
        raise ValueError("Disable drag, SRP and third bodies for this two-body optimizer")
    if c.adcs or c.body_engine or c.gravity_gradient:
        raise ValueError("Disable attitude control, body-engine and gravity gradient")
    if (
        c.rcs_duty
        or c.dipole_am2
        or c.stage_s
        or c.drop_kg
        or c.samples
        or c.dispersions
        or c.sensor_fault
        or c.actuator_fault
        or c.hazard
    ):
        raise ValueError("Unsupported active, staged or stochastic option in optimizer")
    if c.duration > 3600.0:
        raise ValueError("Finite-burn optimizer duration is limited to 3600 s")


def _initial_energy(config: Config) -> tuple[np.ndarray, np.ndarray, float]:
    b = BODIES_3D[config.body]
    state = launch_state(config, b, config.craft(), {})[0]
    r0 = np.asarray(state[:3], dtype=float)
    v0 = np.asarray(state[3:6], dtype=float)
    energy = 0.5 * float(v0 @ v0) - b.mu / float(np.linalg.norm(r0))
    return r0, v0, energy


def optimize_finite_burn(
    config: Config,
    target_delta_v_mps: float | None = None,
    tolerance_mps: float = 0.5,
    max_iterations: int = 16,
) -> Dict[str, Any]:
    """Find a finite burn duration matching an ideal impulsive energy change."""
    _validate_config(config)
    target = config.delta_v if target_delta_v_mps is None else target_delta_v_mps
    target = _finite(target, "target_delta_v_mps", 0.0, 3000.0)
    tol = _finite(tolerance_mps, "tolerance_mps", 1e-4, 100.0)
    if type(max_iterations) is not int or not 4 <= max_iterations <= 32:
        raise ValueError("max_iterations must be an integer in [4, 32]")
    b = BODIES_3D[config.body]
    craft = config.craft()
    r0, v0, e0 = _initial_energy(config)
    r0_mag = float(np.linalg.norm(r0))
    v0_mag = float(np.linalg.norm(v0))
    if r0_mag <= 0 or v0_mag <= 0:
        raise ValueError("Invalid initial state")
    v_ideal = v0 + (v0 / v0_mag) * target
    target_energy = 0.5 * float(v_ideal @ v_ideal) - b.mu / r0_mag
    initial_mass = craft.dry + craft.fuel
    max_burn = min(config.duration, 10000.0)

    def evaluate(burn_s: float) -> tuple[float, dict[str, Any]]:
        trial = replace(config, burn_s=float(burn_s))
        result = simulate(trial)
        final = result["history"][-1]
        rf = np.asarray(final["r"], dtype=float)
        vf = np.asarray(final["v"], dtype=float)
        energy = 0.5 * float(vf @ vf) - b.mu / float(np.linalg.norm(rf))
        # Velocity at r0 on the same two-body energy shell.
        v_equiv = math.sqrt(max(0.0, 2.0 * (energy + b.mu / r0_mag)))
        dv_equiv = v_equiv - v0_mag
        final_mass = float(final["mass_kg"])
        fuel_used = float(result["summary"]["fuel_used_kg"])
        rocket_dv = (
            craft.isp * G0 * math.log(initial_mass / max(final_mass, 1e-12))
            if fuel_used > 0.0 and final_mass > 0.0
            else 0.0
        )
        return dv_equiv, dict(
            result=result,
            energy_j_kg=energy,
            energy_error_j_kg=energy - target_energy,
            equivalent_delta_v_mps=dv_equiv,
            rocket_equation_delta_v_mps=rocket_dv,
            fuel_used_kg=fuel_used,
            final_radius_m=float(np.linalg.norm(rf)),
            final_speed_mps=float(np.linalg.norm(vf)),
            final_mass_kg=final_mass,
            violations=list(result["summary"]["violations"]),
            events=result["events"],
        )

    if target == 0.0:
        dv, info = evaluate(0.0)
        info.update(burn_duration_s=0.0, iterations=0, evaluations=1, converged=True, delta_v_error_mps=dv)
        info.update(
            optimizer="finite_burn_bisection",
            target_delta_v_mps=target,
            initial_specific_energy_j_kg=e0,
            target_specific_energy_j_kg=target_energy,
            ideal_impulse_velocity_mps=v_ideal.tolist(),
            initial_radius_m=r0_mag,
            initial_speed_mps=v0_mag,
            assumptions=list(ASSUMPTIONS),
            notice=NOTICE,
        )
        return info

    high = max_burn
    dv_high, info_high = evaluate(high)
    if dv_high < target - tol:
        raise ValueError(
            "Target delta-v is not reachable within the configured duration and propellant"
        )
    if dv_high > target + tol and info_high["violations"]:
        # Depletion or another terminal violation can make the achievable bound
        # non-monotonic; report the reachable high-burn result clearly.
        pass
    low = 0.0
    dv_low, info_low = evaluate(low)
    if dv_low > target + tol:
        raise ValueError("Initial state already exceeds target energy")
    best_dv, best_info = dv_low, info_low
    best_burn = 0.0
    iterations = 0
    evaluations = 2
    converged = abs(dv_low - target) <= tol
    if converged:
        best_dv, best_info, best_burn = dv_low, info_low, 0.0
    else:
        for iterations in range(1, max_iterations + 1):
            mid = 0.5 * (low + high)
            dv_mid, info_mid = evaluate(mid)
            evaluations += 1
            if abs(dv_mid - target) <= tol:
                best_dv, best_info, best_burn = dv_mid, info_mid, mid
                converged = True
                break
            if dv_mid < target:
                low = mid
            else:
                high = mid
            # Keep the closest endpoint seen so far.
            if abs(dv_mid - target) < abs(best_dv - target):
                best_dv, best_info, best_burn = dv_mid, info_mid, mid
            if high - low <= 1e-6:
                break
        if abs(best_dv - target) <= tol and not converged:
            converged = True

    if abs(dv_high - target) < abs(best_dv - target):
        best_dv, best_info, best_burn = dv_high, info_high, high

    final_info = dict(best_info)
    final_info.pop("result", None)
    final_info.update(
        optimizer="finite_burn_bisection",
        target_delta_v_mps=target,
        tolerance_mps=tol,
        burn_duration_s=float(best_burn),
        iterations=int(iterations),
        evaluations=int(evaluations),
        converged=bool(converged),
        delta_v_error_mps=float(best_dv - target),
        equivalent_delta_v_mps=float(best_dv),
        initial_specific_energy_j_kg=float(e0),
        target_specific_energy_j_kg=float(target_energy),
        ideal_impulse_velocity_mps=v_ideal.tolist(),
        initial_radius_m=float(r0_mag),
        initial_speed_mps=float(v0_mag),
        finite_burn_loss_mps=float(
            final_info["rocket_equation_delta_v_mps"] - best_dv
        ),
        assumptions=list(ASSUMPTIONS),
        notice=NOTICE,
    )
    if not converged:
        raise ValueError(
            "Finite-burn bisection did not converge within tolerance; reduce tolerance or increase iterations"
        )
    return final_info


def parse_request(data: Mapping[str, Any]) -> Dict[str, Any]:
    if not isinstance(data, Mapping):
        raise ValueError("Request must be an object")
    allowed = {
        "config",
        "target_delta_v_mps",
        "tolerance_mps",
        "max_iterations",
    }
    if set(data) - allowed:
        raise ValueError("Unexpected optimizer request field")
    raw = data.get("config")
    if not isinstance(raw, Mapping):
        raise ValueError("config must be an object")
    config = Config(**dict(raw))
    kwargs = {k: v for k, v in data.items() if k != "config"}
    return dict(config=config, **kwargs)


def target_apoapsis_burn(
    config: Config,
    target_apoapsis_km: float,
    tolerance_km: float = 1.0,
    max_iterations: int = 24,
) -> Dict[str, Any]:
    """Find a two-body finite burn duration targeting an elliptic apoapsis altitude."""
    _validate_config(config)
    craft = config.craft()
    if craft.thrust <= 0.0:
        raise ValueError("Zero-thrust spacecraft cannot execute a finite burn")
    if craft.fuel <= 0.0:
        raise ValueError("Zero-propellant spacecraft cannot execute a finite burn")
    target_km = _finite(target_apoapsis_km, "target_apoapsis_km", 1.0, 200000.0)
    tol_km = _finite(tolerance_km, "tolerance_km", 1e-3, 1000.0)
    if type(max_iterations) is not int or not 4 <= max_iterations <= 32:
        raise ValueError("max_iterations must be an integer in [4, 32]")

    b = BODIES_3D[config.body]
    r0, _, e0 = _initial_energy(config)
    r0_mag = float(np.linalg.norm(r0))
    r_ap_target = b.radius + target_km * 1000.0
    if r_ap_target <= r0_mag:
        raise ValueError("target_apoapsis_km must exceed the initial orbital altitude")
    a_transfer = 0.5 * (r0_mag + r_ap_target)
    dv1_hohmann = math.sqrt(b.mu * (2.0 / r0_mag - 1.0 / a_transfer)) - math.sqrt(
        b.mu / r0_mag
    )
    initial_mass = craft.dry + craft.fuel
    max_burn = min(config.duration, 10000.0)

    def evaluate(burn_s: float) -> tuple[float, Dict[str, Any]]:
        trial = replace(config, burn_s=float(burn_s))
        result = simulate(trial)
        final = result["history"][-1]
        rf = np.asarray(final["r"], dtype=float)
        vf = np.asarray(final["v"], dtype=float)
        final_mass = float(final["mass_kg"])
        fuel_used = float(result["summary"]["fuel_used_kg"])
        rocket_dv = (
            craft.isp * G0 * math.log(initial_mass / max(final_mass, 1e-12))
            if fuel_used > 0.0 and final_mass > 0.0
            else 0.0
        )
        energy = 0.5 * float(vf @ vf) - b.mu / float(np.linalg.norm(rf))
        if energy >= 0.0:
            return float("inf"), dict(
                escaped=True,
                apoapsis_km=None,
                periapsis_km=None,
                semi_major_axis_m=None,
                eccentricity=None,
                fuel_used_kg=fuel_used,
                rocket_equation_delta_v_mps=rocket_dv,
                final_mass_kg=final_mass,
                violations=list(result["summary"]["violations"]),
            )
        sma, ecc, *_ = elements(b.mu, rf, vf)
        ap_km = (sma * (1.0 + ecc) - b.radius) / 1000.0
        pe_km = (sma * (1.0 - ecc) - b.radius) / 1000.0
        return ap_km, dict(
            escaped=False,
            apoapsis_km=float(ap_km),
            periapsis_km=float(pe_km),
            semi_major_axis_m=float(sma),
            eccentricity=float(ecc),
            fuel_used_kg=fuel_used,
            rocket_equation_delta_v_mps=rocket_dv,
            final_mass_kg=final_mass,
            violations=list(result["summary"]["violations"]),
        )

    low = 0.0
    ap_low, info_low = evaluate(low)
    if ap_low > target_km + tol_km:
        raise ValueError("Initial orbit already exceeds target apoapsis")
    high = max_burn
    ap_high, info_high = evaluate(high)
    if ap_high < target_km - tol_km:
        raise ValueError(
            "Target apoapsis is not reachable within the configured duration and propellant"
        )

    best_burn, best_ap, best_info = low, ap_low, info_low
    converged = abs(ap_low - target_km) <= tol_km
    iterations = 0
    evaluations = 2
    if not converged and abs(ap_high - target_km) <= tol_km:
        best_burn, best_ap, best_info = high, ap_high, info_high
        converged = True
    elif not converged:
        for iterations in range(1, max_iterations + 1):
            mid = 0.5 * (low + high)
            ap_mid, info_mid = evaluate(mid)
            evaluations += 1
            if math.isfinite(ap_mid) and abs(ap_mid - target_km) <= tol_km:
                best_burn, best_ap, best_info = mid, ap_mid, info_mid
                converged = True
                break
            if ap_mid < target_km:
                low = mid
            else:
                high = mid
            if math.isfinite(ap_mid) and (
                not math.isfinite(best_ap)
                or abs(ap_mid - target_km) < abs(best_ap - target_km)
            ):
                best_burn, best_ap, best_info = mid, ap_mid, info_mid
            if high - low <= 1e-6:
                break
        if math.isfinite(best_ap) and abs(best_ap - target_km) <= tol_km:
            converged = True

    if not converged or best_info["escaped"]:
        raise ValueError(
            "Apoapsis targeting did not converge to an elliptic orbit within tolerance"
        )

    return dict(
        optimizer="finite_burn_apoapsis_bisection",
        target_apoapsis_km=target_km,
        tolerance_km=tol_km,
        burn_duration_s=float(best_burn),
        apoapsis_km=best_info["apoapsis_km"],
        apoapsis_error_km=float(best_ap - target_km),
        periapsis_km=best_info["periapsis_km"],
        semi_major_axis_m=best_info["semi_major_axis_m"],
        eccentricity=best_info["eccentricity"],
        fuel_used_kg=best_info["fuel_used_kg"],
        final_mass_kg=best_info["final_mass_kg"],
        rocket_equation_delta_v_mps=best_info["rocket_equation_delta_v_mps"],
        hohmann_dv1_reference_mps=float(dv1_hohmann),
        finite_burn_loss_mps=float(
            best_info["rocket_equation_delta_v_mps"] - dv1_hohmann
        ),
        initial_specific_energy_j_kg=float(e0),
        iterations=int(iterations),
        evaluations=int(evaluations),
        converged=True,
        violations=best_info["violations"],
        limits=dict(
            two_body_point_mass=True,
            single_velocity_aligned_burn=True,
            elliptic_targets_only=True,
            requires_positive_thrust_and_fuel=True,
            max_duration_s=3600.0,
        ),
        assumptions=list(ASSUMPTIONS),
        notice=NOTICE,
    )


def parse_apoapsis_request(data: Mapping[str, Any]) -> Dict[str, Any]:
    if not isinstance(data, Mapping):
        raise ValueError("Request must be an object")
    allowed = {
        "config",
        "target_apoapsis_km",
        "tolerance_km",
        "max_iterations",
    }
    if set(data) - allowed:
        raise ValueError("Unexpected apoapsis-targeting request field")
    raw = data.get("config")
    if not isinstance(raw, Mapping):
        raise ValueError("config must be an object")
    if "target_apoapsis_km" not in data:
        raise ValueError("target_apoapsis_km is required")
    config = Config(**dict(raw))
    kwargs = {k: v for k, v in data.items() if k != "config"}
    return dict(config=config, **kwargs)
