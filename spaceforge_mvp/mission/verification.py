"""Executable analytical checks. Reference flights use the same collision and termination code as training."""

from functools import lru_cache
import math
import json
import numpy as np
from .bodies import BODIES, earth_density
from .params import MissionSpec, validate_spec
from .physics import MissionSim, reference_action
from .transfer import transfer, SOLAR_PRESSURE
from .provenance import digest, MODEL


def coast(steps):
    body = BODIES["earth"]
    sim = MissionSim(
        MissionSpec(goal_type="orbit_insertion", target_altitude_km=400), body
    )
    radius = body.radius_m + 400000
    speed = math.sqrt(body.mu_m3_s2 / radius)
    period = math.tau * radius / speed
    sim.vel[:] = [0, -speed]
    start = sim.pos.copy()
    drift_e = drift_h = 0.0
    for _ in range(steps):
        sim.step(0.0, 0.0, period / steps)
        x, y = sim.pos
        u, v = sim.vel
        energy = 0.5 * (u * u + v * v) - body.mu_m3_s2 / math.hypot(x, y)
        drift_e = max(drift_e, abs(1 + 2 * energy / speed**2))
        drift_h = max(drift_h, abs(1 + (x * v - y * u) / (radius * speed)))
    return float(np.linalg.norm(sim.pos - start)), float(drift_e), float(drift_h)


@lru_cache(maxsize=1)
def benchmarks():
    checks = []

    def check(label, actual, reference, tolerance, unit):
        checks.append(
            dict(
                label=label,
                actual=float(actual),
                reference=reference,
                unit=unit,
                tolerance=tolerance,
                passed=bool(abs(actual - reference) <= tolerance),
            )
        )

    # Rounded independent analytical targets, see docs/physics_validation.md.
    for key, h, g, escape, speed in (
        ("earth", 400, 9.82022, 11186.13, 7672.59),
        ("moon", 100, 1.62422, 2375.68, 1633.50),
        ("mars", 250, 3.72787, 5027.05, 3430.40),
    ):
        b = BODIES[key]
        check(b.name + " surface gravity", b.gravity, g, 0.0001, "m/s²")
        check(b.name + " escape", b.escape_speed, escape, 0.05, "m/s")
        check(f"{b.name} at {h} km", b.circular_speed(h * 1000), speed, 0.05, "m/s")
    b = BODIES["earth"]
    check(
        "400 km period",
        math.tau * (b.radius_m + 400000) / b.circular_speed(400000) / 60,
        92.4,
        0.03,
        "min",
    )
    check("GEO period", math.tau * math.sqrt(42164000**3 / b.mu_m3_s2), 86164.1, 1, "s")
    for km, rho in (
        (0, 1.225),
        (10, 0.41351),
        (20, 0.08891),
        (50, 0.0010269),
        (80, 0.000018458),
    ):
        check(f"USSA at {km} km", earth_density(km * 1000), rho, rho * 1e-5, "kg/m³")
    check("Solar pressure at 1 au",SOLAR_PRESSURE,4.56e-6,3e-8,"N/m²")
    check("Moon half ellipse",transfer(BODIES["moon"],100000)["coast_days"],4.98,.02,"days")
    check("Mars half ellipse",transfer(BODIES["mars"],250000)["coast_days"],258.9,.2,"days")
    err, e, h = coast(360)
    order = math.log2(coast(90)[0] / coast(180)[0])
    check("Coast position error", err, 0, 1, "m")
    check("Max energy drift", e, 0, 1e-8, "fraction")
    check("Max angular momentum drift", h, 0, 1e-8, "fraction")
    check("RK4 position convergence", order, 4, 0.3, "order")
    sim = MissionSim(validate_spec(MissionSpec()), b)
    sim._update_time_hazards()
    stage = sim.active_stage
    m = sim.mass_kg
    sim._burn_fuel(
        stage.thrust_n,
        stage.fuel_capacity_kg * stage.exhaust_velocity_mps / stage.thrust_n,
    )
    check(
        "Stage separation mass",
        sim.mass_kg,
        m - stage.dry_mass_kg - stage.fuel_capacity_kg,
        1e-6,
        "kg",
    )
    return dict(
        model_version=MODEL,
        checks=checks,
        passed=all(x["passed"] for x in checks),
        max_drift=max(e, h),
    )


def evaluate(scene):
    from .env import MissionEnv

    spec, body = scene.spec, scene.body
    stats = scene.rocket_stats()
    env = MissionEnv(scene=scene)
    env.reset(seed=1)
    exposed = set()
    for _ in range(env.max_steps):
        action, _ = reference_action(env.sim)
        _, _, done, truncated, info = env.step(action)
        for row in scene.hazard_schedule["timeline"]:
            if row["start_s"] <= env.sim.time < row["end_s"]:
                exposed.add(row["label"])
        if done or truncated:
            break
    t = env.sim.time
    v = body.circular_speed(scene.target_altitude_m)
    target = v * math.sqrt(1 + spec.target_eccentricity)
    transfer_plan=None
    if scene.kind == "launch":
        base, loss = target, 1500.0
        method = "Periapsis speed plus an assumed 1,500 m/s gravity and drag allowance (1,000–2,200)."
    elif scene.kind=="transfer" and spec.arrival_profile=="earth_transfer":
        transfer_plan=transfer(body,scene.target_altitude_m)
        base,loss=abs(transfer_plan["arrival_mps"]-target),0.
        method=(f"Earth departure from 200 km requires {transfer_plan['departure_mps']:.1f} m/s. "
                f"Ideal coast {transfer_plan['coast_days']:.2f} days. The trained stage starts at arrival, "
                f"{transfer_plan['arrival_mps']:.1f} m/s. Only its capture burn counts here.")
    elif scene.kind == "transfer":
        base, loss = abs(1.18 * v - target), 0.0
        method = "Arrival only. Brake from 1.18 times circular speed. No interplanetary transit or losses."
    elif scene.kind == "landing":
        base, loss = (
            math.hypot(body.default_descent_mps, body.default_descent_mps * 0.12),
            body.gravity * t,
        )
        method = "Cancel initial speed plus surface gravity over reference duration. Ignores helpful drag."
    else:
        base, loss = 4 * math.hypot(20, 1.8) / spec.time_limit_s, 0.0
        method = "Symmetric constant acceleration and braking in the time allowed, ignoring orbital coupling."
    required = base + loss
    margin = stats["delta_v_mps"] - required
    warnings = []
    if margin < 0:
        warnings.append(f"Estimated speed budget is short by {-margin:.1f} m/s.")
    twr = stats["liftoff_thrust_to_weight"]
    if scene.kind == "launch" and twr <= 1:
        warnings.append(
            f"Initial thrust is {100 * (1 - twr):.1f}% below weight. The vehicle must burn fuel before rising."
        )
    clearance = scene.target_altitude_m - body.atmosphere_cutoff_m
    if scene.kind != "landing" and clearance <= 0:
        warnings.append(
            f"Target is {-clearance / 1000:.1f} km below the model atmosphere boundary."
        )
    if not info["success"]:
        warnings.append(
            f"Reference flight at {t:.2f} s — {info['outcome_label'].lower()}. A different policy may succeed."
        )
    risk = min(
        100,
        round(
            15
            + 20 * bool(warnings)
            + 25 * (not info["success"])
            + 5 * len(exposed)
            + 20 * min(1, required / max(1, stats["delta_v_mps"]))
        ),
    )
    feasibility = dict(transfer=transfer_plan,
        available_mps=round(stats["delta_v_mps"], 2),
        required_mps=round(required, 2),
        losses_mps=round(loss, 2),
        margin_mps=round(margin, 2),
        twr=round(twr, 4),
        method=method,
        reference_success=info["success"],
        outcome=info["outcome_label"],
        reference_s=round(t, 3),
        time_remaining_s=round(spec.time_limit_s - t, 3),
        atmosphere_clearance_m=clearance if scene.kind != "landing" else None,
        warnings=warnings,
        exposure=sorted(exposed),
        difficulty_score=risk,
        reference_fuel_remaining_kg=round(sum(env.sim.fuel), 2),
        reference_hull=round(env.sim.health, 4),
    )
    # Cross-check staged values using a destructive mass ledger vs the sum-of-upper-stages implementation.
    m = stats["gross_mass_kg"]
    expected = 0.0
    for stage in stats["stages"]:
        after = m - stage["fuel_capacity_kg"]
        expected += stage["exhaust_velocity_mps"] * math.log(m / after)
        m = after - stage["dry_mass_kg"]
    tests = [
        dict(
            label="Vehicle ideal Δv",
            unit="m/s",
            actual=stats["delta_v_mps"],
            reference=expected,
            tolerance=1e-6,
        ),
        dict(
            label="Initial thrust / weight",
            unit="ratio",
            actual=stats["liftoff_thrust_to_weight"],
            reference=stats["stages"][0]["thrust_n"]
            * body.radius_m**2
            / (stats["gross_mass_kg"] * body.mu_m3_s2),
            tolerance=1e-8,
        ),
    ]
    for test in tests:
        test["passed"] = abs(test["actual"] - test["reference"]) <= test["tolerance"]
    b = benchmarks()
    verification = {
        **b,
        "checks": b["checks"] + tests,
        "passed": b["passed"] and all(x["passed"] for x in tests),
        "spec_hash": digest(spec.to_dict()),
        "seed": spec.seed,
        "noise_seed": 1,
    }
    return dict(feasibility=feasibility, verification=verification, screening=env.screening(),
                notice="Decision support only. Not flight certification.")


if __name__ == "__main__":
    data = benchmarks()
    print(json.dumps(data, indent=2, allow_nan=False))
    raise SystemExit(0 if data["passed"] else 1)

def compare_obstacles(scene, policy, replay, cancelled):
    """Controlled comparison with frozen policy parameters and observation noise."""
    from copy import deepcopy
    from dataclasses import replace
    from .policies import FlightPolicy,run_policy_episode
    from .scene import build_scene

    def summarize(label, case, result):
        screening=result["screening"]
        closest=screening["closest"]
        return dict(
            label=label, layout_seed=case.spec.seed if case.asteroids else None,
            layout_sha256=digest([x.to_dict() for x in case.asteroids]),
            goal_reached=result["success"], outcome=result["outcome_label"],
            elapsed_s=result["duration_s"], fuel_fraction=result["final"]["fuel"],
            status=screening["status"], screened=screening["screened"],
            generated=screening["generated"], impacts=screening["impacts"],
            closest=closest[0] if closest else None,
            impact_events=[e for e in result["events"] if "encounter" in e],
        )

    model=policy.to_model()
    rows=[summarize("Training layout",scene,replay)]
    if scene.asteroids:
        spec=deepcopy(scene.spec)
        spec.seed=(spec.seed+1)%(2**32)
        for label,case in (("Particles removed",replace(scene,asteroids=[])),
                           ("Alternate layout",build_scene(spec))):
            fixed=FlightPolicy.from_model(case,model)
            if digest(fixed.to_model())!=digest(model):
                raise ValueError("Policy changed during comparison")
            result=run_policy_episode(case,fixed,seed=1,record_frames=False,cancelled=cancelled)
            rows.append(summarize(label,case,result))
    return dict(
        notice="Decision support only. Not flight certification.",
        policy_sha256=digest(model),noise_seed=1,rows=rows,
        limitation="Pilot inputs exclude obstacle tracks. No impact does not demonstrate active avoidance. A single alternate layout cannot establish reliability.",
    )
