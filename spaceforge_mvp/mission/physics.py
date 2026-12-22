"""Rocket flight physics for the mission studio.

Two-dimensional orbital-plane mechanics around a spherical body:

* inverse-square gravity,
* thrust along the vehicle's attitude (with rotational inertia and rate limits),
* exponential-atmosphere drag,
* propellant burn with mass change and stage separation,
* hazard effects that act on the vehicle (engine failure, fuel leak, wind,
  solar-storm radiation damage).

The step integrates translation with RK4.  Attitude is a damped, torque-limited
tracker following the commanded thrust direction; the policy therefore learns
thrust magnitude and steering angle rather than raw reaction-wheel torques.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

from . import docking
from .transfer import transfer, pressure_acceleration
from .bodies import vehicle, earth_density, BodySpec, RocketSpec
from .params import DesignMods, HazardsConfig, MissionSpec

DIFFICULTY_FACTOR = {"easy": 0.6, "normal": 1.0, "hard": 1.5}
DIFFICULTY_TIME = {"easy": 1.15, "normal": 1.0, "hard": 0.9}
STORM_START_FRACTION = {"early": 0.15, "mid": 0.4, "late": 0.65}
STORM_END_FRACTION = 0.97


def wrap_pi(angle: float) -> float:
    return (angle + math.pi) % (2.0 * math.pi) - math.pi


def local_frame(pos: np.ndarray) -> Tuple[np.ndarray, np.ndarray, float]:
    """Return (radial_out, prograde_tangent, r) at ``pos``.

    The tangent points clockwise in the x-y plane, so a rocket launched from
    the top of the body (0, R) sees prograde to the right (+x).
    """
    x = float(pos[0])
    y = float(pos[1])
    r = math.hypot(x, y)
    if r < 1e-9:
        return np.array([0.0, 1.0]), np.array([1.0, 0.0]), 0.0
    r_hat = np.array([x / r, y / r], dtype=np.float64)
    t_hat = np.array([r_hat[1], -r_hat[0]], dtype=np.float64)
    return r_hat, t_hat, r


@dataclass
class ContactInfo:
    radial_speed: float
    tangential_speed: float
    tilt_deg: float
    pad_offset_m: float
    speed: float
    altitude_m: float = 0.0


class MissionSim:
    """One isolated rocket flight with hazards enabled from the mission spec."""

    def __init__(self, spec: MissionSpec, body: BodySpec, nominal_time: float = 0.0):
        self.spec = spec
        self.body = body
        self.rocket: RocketSpec = vehicle(spec)
        self.mods: DesignMods = spec.mods
        self.hazards: HazardsConfig = spec.hazards
        self.kind = spec.resolved_kind()
        self.difficulty = spec.difficulty
        self.diff_factor = DIFFICULTY_FACTOR.get(self.difficulty, 1.0)
        self.time_limit = spec.resolved_time_limit_s()
        self.dt_sim = 0.25 if self.kind == "landing" else 1.0
        self.target_altitude_m = (
            float(spec.resolved_altitude_km() or 0.0) * 1_000.0 if self.kind != "landing" else 0.0
        )

        # --- staged propellant state ---
        fuel_mult = (spec.fuel_pct / 100.0) * self.mods.fuel_capacity_mult
        self.initial_fuel = [stage.fuel_capacity_kg * fuel_mult for stage in self.rocket.stages]
        self.fuel: List[float] = list(self.initial_fuel)
        self.stage = 0
        self._skip_empty_stages()

        # --- dynamics state ---
        self.time = 0.0
        self.tilt = 0.0
        self.omega = 0.0
        self.throttle = 0.0
        self.thrust_n = 0.0
        self.fuel_used = 0.0
        self.destroyed_cause: Optional[str] = None
        self.contact: Optional[ContactInfo] = None
        self.escaped = False
        self.on_pad = False
        self.engine_failed = False
        self.storm_active = False
        self.sensor_failed = False
        self.wind_enabled = self.leaking = False
        self.wind_active = False
        self.health = 1.0
        self.events: List[Dict[str, Any]] = []
        self._logged: set[str] = set()
        self._prev_fuel_total = sum(self.fuel)
        self._engine_failure_done = False
        self._storm_logged = False
        self._sensor_logged = False

        self.port = np.array([0., body.radius_m + self.target_altitude_m])
        self.docking_outcome = None
        if self.kind == "docking":
            self.pos = self.port + docking.START
            self.vel = np.zeros(2)
            self.tilt = math.pi / 2
            self.dock_transition = docking.transition(body.mu_m3_s2, self.port[1], self.dt_sim)
        elif self.kind == "landing":
            alt = body.default_landing_alt_km * 1_000.0
            self.pos = np.array([0.0, body.radius_m + alt], dtype=np.float64)
            descent = body.default_descent_mps
            drift = 0.12 * descent
            self.vel = np.array([drift, -descent], dtype=np.float64)
            self.tilt = 0.0
        elif self.kind == "transfer":
            alt = self.target_altitude_m
            self.pos = np.array([body.radius_m + alt, 0.0], dtype=np.float64)
            v_circ = math.sqrt(body.mu_m3_s2 / (body.radius_m + alt))
            r_hat, t_hat, _ = local_frame(self.pos)
            speed = transfer(body,alt)["arrival_mps"] if spec.arrival_profile=="earth_transfer" else 1.18*v_circ
            self.vel = speed * t_hat
            self.tilt = 0.0
        else:
            # launch: resting on the pad at the top of the body
            self.pos = np.array([0.0, body.radius_m + 1.0], dtype=np.float64)
            self.vel = np.zeros(2, dtype=np.float64)
            self.tilt = 0.0
            self.on_pad = True

        self.windows = {}
        for item in spec.hazard_timeline:
            self.windows.setdefault(item["type"], []).append((item["start_s"], item["end_s"]))
        self._compute_fuel_windows(self.time_limit)

    # ------------------------------------------------------------------ setup
    def _compute_fuel_windows(self, horizon: float) -> None:
        self.leak_rate_kg_s = 0.0
        if self.hazards.fuel_leak:
            total_initial = sum(self.initial_fuel)
            self.leak_rate_kg_s = total_initial * 0.00018 * self.diff_factor
        self.engine_fail_time: Optional[float] = None
        self.engine_fail_duration = 6.0
        if self.hazards.engine_failure and self.hazards.engine_failure_time_s is not None:
            self.engine_fail_time = float(self.hazards.engine_failure_time_s)
            self.engine_fail_duration = 6.0 * self.diff_factor
        self.storm_window: Optional[Tuple[float, float]] = None
        if self.hazards.solar_storm:
            start_frac = STORM_START_FRACTION.get(self.hazards.solar_storm_timing, 0.65)
            self.storm_window = (horizon * start_frac, horizon * STORM_END_FRACTION)
        self.sensor_window: Optional[Tuple[float, float]] = None
        if self.hazards.sensor_failure:
            self.sensor_window = (horizon * 0.35, horizon * 0.75)

    def _skip_empty_stages(self) -> None:
        while self.stage < len(self.fuel) - 1 and self.fuel[self.stage] <= 1e-9:
            self.stage += 1

    # ------------------------------------------------------------------ mass
    @property
    def active_stage(self):
        if self.stage >= len(self.rocket.stages):
            return None
        return self.rocket.stages[self.stage]

    @property
    def mass_kg(self) -> float:
        remaining = sum(stage.dry_mass_kg for stage in self.rocket.stages[self.stage :])
        remaining += sum(self.fuel[self.stage :])
        return remaining + float(self.spec.payload_kg)

    @property
    def fuel_fraction(self) -> float:
        total_initial = sum(self.initial_fuel)
        if total_initial <= 0:
            return 0.0
        return max(0.0, min(1.0, sum(self.fuel) / total_initial))

    @property
    def altitude_m(self) -> float:
        return float(np.linalg.norm(self.pos)) - self.body.radius_m

    def local_components(self) -> Tuple[float, float]:
        r_hat, t_hat, _ = local_frame(self.pos)
        return float(np.dot(self.vel, r_hat)), float(np.dot(self.vel, t_hat))

    def orbital_speed(self) -> float:
        r = max(1.0, float(np.linalg.norm(self.pos)))
        return math.sqrt(self.body.mu_m3_s2 / r)

    # --------------------------------------------------------------- hazards
    def _active(self, key, default):
        windows = self.windows.get(key)
        if windows is not None:
            return any(a <= self.time < b for a, b in windows)
        return default

    def _update_time_hazards(self) -> None:
        t = self.time
        engine = self.engine_fail_time
        for key, attr, active, start, stop, stop_key in (
            ("engine_failure", "engine_failed", engine is not None and engine <= t < engine + self.engine_fail_duration,
             "Engine failure", "Engine restart", "engine_restart"),
            ("solar_storm", "storm_active", self.storm_window and self.storm_window[0] <= t <= self.storm_window[1],
             "Solar storm", "Solar storm passed", "solar_storm_end"),
            ("sensor_failure", "sensor_failed", self.sensor_window and self.sensor_window[0] <= t <= self.sensor_window[1],
             "Sensor failure", "Sensors restored", "sensor_failure_end"),
        ):
            on = self._active(key, bool(active))
            if on != getattr(self, attr):
                setattr(self, attr, on)
                self.events.append({"t": round(t, 2), "type": key if on else stop_key, "label": start if on else stop})
        self.wind_enabled = self._active("wind", self.hazards.wind)
        self.leaking = self._active("fuel_leak", self.hazards.fuel_leak)

    def _dock(self, command, dt):
        self._update_time_hazards()
        if self.mods.soft_capture and math.hypot(*(self.pos - self.port)) <= 5.:
            command = docking.guidance(self.pos - self.port, self.vel, cruise=.2, glide_time=14.)
            self._maybe_log("soft_capture", "Docking brake engaged")
        self.throttle = min(1., math.hypot(*command))
        stage = self.active_stage
        accel = command / max(1., math.hypot(*command)) * docking.AUTHORITY * self.engine_efficiency()
        self.thrust_n = math.hypot(*accel) * self.mass_kg
        if self.thrust_n:
            fraction = min(1., self.fuel[self.stage] * stage.exhaust_velocity_mps / (dt * self.thrust_n))
            accel *= fraction
            self.thrust_n *= fraction
        phi, gamma = self.dock_transition if dt == self.dt_sim else docking.transition(
            self.body.mu_m3_s2, self.port[1], dt)
        start = self.pos - self.port
        state = phi @ np.concatenate((start, self.vel)) + gamma @ accel
        contact = docking.first_contact(start, state[:2])
        fraction = 1. if contact is None else contact
        self.pos = self.port + start + fraction * (state[:2] - start)
        self.vel += fraction * (state[2:] - self.vel)
        self._burn_fuel(self.thrust_n, dt * fraction)
        self.time += dt * fraction
        self._apply_solar_damage(dt * fraction)
        if contact is not None:
            success = math.hypot(*self.vel) < docking.MAX_SPEED
            self.docking_outcome = "docked" if success else "station_collision"
            self.events.append({"t": round(self.time, 2), "type": self.docking_outcome,
                                "label": "Docked" if success else "Station impact"})
        self.escaped = math.hypot(*(self.pos - self.port)) > 100.
        return self.telemetry()

    def engine_efficiency(self) -> float:
        factor = float(self.mods.thrust_mult)
        if self.engine_failed:
            factor *= 0.55 if self.mods.redundant_engines else 0.0
        return factor

    def _atmosphere(self, altitude_m: float) -> Tuple[float, float]:
        b = self.body
        if b.atmosphere_rho0 <= 0.0 or altitude_m >= b.atmosphere_cutoff_m:
            return 0.0, 0.0
        height = max(0.0, altitude_m)
        density = (earth_density(height) if b.key == "earth" else
                   b.atmosphere_rho0 * math.exp(-height / b.atmosphere_scale_height_m))
        ratio = density / b.atmosphere_rho0
        return density, ratio

    # ------------------------------------------------------------- attitude
    def _attitude_step(self, dt: float, desired_tilt: float) -> None:
        err = wrap_pi(desired_tilt - self.tilt)
        kp, kd = 7.0, 4.2
        # Uniform cylinder about a transverse axis. Actuator sizing is an assumption.
        length = self.rocket.length_m * (self.rocket.stage_count-self.stage)/self.rocket.stage_count
        self.inertia = self.mass_kg * (length**2 + .75*self.rocket.diameter_m**2) / 12.
        max_torque = self.inertia * 4.5
        alpha_max = max_torque / self.inertia
        omega_max = 1.9
        alpha = kp * err - kd * self.omega
        alpha = max(-alpha_max, min(alpha_max, alpha))
        sub = max(1, int(math.ceil(dt / 0.1)))
        h = dt / sub
        for _ in range(sub):
            err = wrap_pi(desired_tilt - self.tilt)
            alpha = max(-alpha_max, min(alpha_max, kp * err - kd * self.omega))
            self.torque_nm = self.inertia * alpha
            self.omega = max(-omega_max, min(omega_max, self.omega + alpha * h))
            self.tilt = wrap_pi(self.tilt + self.omega * h)

    # ---------------------------------------------------------------- forces
    def _accel(self, pos: np.ndarray, vel: np.ndarray, mass: float, t: float, throttle: float, tilt: float) -> np.ndarray:
        r_hat, t_hat, r = local_frame(pos)
        r_safe = max(r, 1.0)
        gravity = -(self.body.mu_m3_s2 / (r_safe * r_safe)) * r_hat
        accel = gravity
        alt = r - self.body.radius_m

        stage = self.active_stage
        thrust_n = 0.0
        if stage is not None and throttle > 0.0 and self.fuel[self.stage] > 1e-9:
            thrust_n = throttle * stage.thrust_n * self.engine_efficiency()
            if thrust_n > 0.0:
                direction = math.cos(tilt) * r_hat + math.sin(tilt) * t_hat
                accel = accel + (thrust_n / max(mass, 1.0)) * direction

        density, ratio = self._atmosphere(alt)
        if density > 0.0:
            v_air = vel.copy()
            if self.wind_enabled and alt<35000.:
                gust = 2.4 * self.diff_factor * ratio * math.sin(2.0 * math.pi * t / 17.0)
                v_air = v_air - (gust * 35.0) * t_hat
            speed = float(np.linalg.norm(v_air))
            if speed > 1e-9:
                drag_mag = 0.5 * density * self.rocket.drag_area_m2 * speed * speed / max(mass, 1.0)
                accel = accel - (drag_mag / speed) * v_air
        if self.spec.solar_pressure and alt>=self.body.atmosphere_cutoff_m:
            accel[0] += pressure_acceleration(self.body,self.rocket.diameter_m,mass)
        return accel

    # ------------------------------------------------------------------ step
    def step(self, throttle_cmd: float, desired_tilt: float, dt: Optional[float] = None) -> Dict[str, Any]:
        """Advance the flight by one control step.

        Parameters are already clipped by the caller: throttle in [0, 1],
        desired_tilt in radians relative to local vertical (+ towards prograde).
        """
        dt = float(dt if dt is not None else self.dt_sim)
        if self.kind == "docking":
            return self._dock(np.array([2 * throttle_cmd - 1, desired_tilt / math.pi]), dt)
        throttle = max(0.0, min(1.0, float(throttle_cmd)))
        self._update_time_hazards()
        self._attitude_step(dt, desired_tilt)

        if self.contact is not None or self.escaped or self.destroyed_cause is not None:
            return self.telemetry()

        stage = self.active_stage
        fuel_available = stage is not None and self.fuel[self.stage] > 1e-9
        if fuel_available and throttle > 0.0:
            thrust_n = throttle * stage.thrust_n * self.engine_efficiency()
        else:
            thrust_n = 0.0
        if thrust_n:
            # Limit impulse to the mass in this stage, including a fractional final burn.
            fraction = min(1., self.fuel[self.stage] * stage.exhaust_velocity_mps / (thrust_n * dt))
            throttle *= fraction
            thrust_n *= fraction
        self.throttle = throttle
        self.thrust_n = thrust_n

        # --- launch pad hold ---
        if self.kind == "launch" and self.on_pad:
            r_hat, _, r = local_frame(self.pos)
            alt = r - self.body.radius_m
            gravity = self.body.mu_m3_s2 / (max(r, 1.0) ** 2)
            lift = (thrust_n / max(self.mass_kg, 1.0)) * math.cos(self.tilt)
            if lift <= gravity or alt < -0.5:
                if throttle > 0.0:
                    self._maybe_log("ignition", "Engines ignited on pad")
                self._burn_fuel(thrust_n, dt)
                self.time += dt
                self._post_time_hazards(dt)
                return self.telemetry()
            self.on_pad = False
            self.events.append({"t": round(self.time, 2), "type": "liftoff", "label": "Liftoff"})

        mass = self.mass_kg
        mdot = thrust_n / stage.exhaust_velocity_mps if thrust_n else 0.
        pos0 = self.pos.copy()
        vel0 = self.vel.copy()
        tilt = self.tilt
        t0 = self.time
        if self.kind == "landing":
            sub = 2
        else:
            sub = 1
        h = dt / sub
        pos, vel = pos0, vel0
        for index in range(sub):
            ts = t0 + index * h
            # Constant mass flow over a command interval, evaluated at each RK node.
            m = mass - mdot * index * h
            mid = m - mdot * h / 2
            k1v = self._accel(pos, vel, m, ts, throttle, tilt)
            k1p = vel
            k2v = self._accel(pos + 0.5 * h * k1p, vel + 0.5 * h * k1v, mid, ts + 0.5 * h, throttle, tilt)
            k2p = vel + 0.5 * h * k1v
            k3v = self._accel(pos + 0.5 * h * k2p, vel + 0.5 * h * k2v, mid, ts + 0.5 * h, throttle, tilt)
            k3p = vel + 0.5 * h * k2v
            k4v = self._accel(pos + h * k3p, vel + h * k3v, m - mdot*h, ts + h, throttle, tilt)
            k4p = vel + h * k3v
            pos = pos + (h / 6.0) * (k1p + 2.0 * k2p + 2.0 * k3p + k4p)
            vel = vel + (h / 6.0) * (k1v + 2.0 * k2v + 2.0 * k3v + k4v)

        self.time += dt
        self._burn_fuel(thrust_n, dt)
        self._post_time_hazards(dt)
        self._apply_solar_damage(dt)

        # --- surface contact / crash handling ---
        r = float(np.linalg.norm(pos))
        if r <= self.body.radius_m:
            r_hat, t_hat, _ = local_frame(pos)
            radial_speed = float(np.dot(vel, r_hat))
            tangential_speed = float(np.dot(vel, t_hat))
            angle = math.atan2(pos[1], pos[0])
            if self.kind == "landing":
                # pad sits at angle pi/2 (top of the body)
                angle_offset = wrap_pi(angle - math.pi / 2.0)
                pad_offset = abs(angle_offset) * self.body.radius_m
            else:
                pad_offset = 0.0
            speed = float(np.linalg.norm(vel))
            self.contact = ContactInfo(
                radial_speed=radial_speed,
                tangential_speed=tangential_speed,
                tilt_deg=math.degrees(self.tilt),
                pad_offset_m=pad_offset,
                speed=speed,
                altitude_m=0.0,
            )
            # clamp to the surface
            self.pos = (self.body.radius_m / max(r, 1.0)) * pos
            self.vel = vel
        else:
            self.pos = pos
            self.vel = vel
            if r > 40.0 * self.body.radius_m:
                self.escaped = True

        return self.telemetry()

    def _burn_fuel(self, thrust_n: float, dt: float) -> None:
        if thrust_n > 0.0:
            stage = self.active_stage
            if stage is not None:
                burn = (thrust_n / stage.exhaust_velocity_mps) * dt
                burn = min(burn, self.fuel[self.stage])
                self.fuel[self.stage] -= burn
                self.fuel_used += burn
                if self.fuel[self.stage] <= 1e-6:
                    self.fuel[self.stage] = 0.0
                    if self.stage < len(self.fuel) - 1:
                        old = self.stage
                        self.stage += 1
                        self._skip_empty_stages()
                        self.events.append(
                            {
                                "t": round(self.time, 2),
                                "type": "staging",
                                "label": f"Stage {old + 1} separated",
                            }
                        )

        # fuel leak drains all tanks proportionally
        if self.leaking and self.leak_rate_kg_s > 0.0:
            total = sum(self.fuel)
            if total > 1e-9:
                leak = min(total, self.leak_rate_kg_s * dt)
                scale = 1.0 - leak / total
                for index in range(len(self.fuel)):
                    self.fuel[index] *= scale
                self.fuel_used += leak
                self._maybe_log("fuel_leak", "Fuel leak detected")
        self._prev_fuel_total = sum(self.fuel)

    def _maybe_log(self, key: str, label: str, kind: str = "info") -> None:
        if key in self._logged:
            return
        self._logged.add(key)
        self.events.append({"t": round(self.time, 2), "type": key, "label": label})

    def _post_time_hazards(self, dt: float) -> None:
        self.wind_active = bool(
            self.wind_enabled and 0.0 < self.altitude_m < 35_000.0 and self.body.atmosphere_rho0 > 0.0
        )
        if self.time >= 0.995 * self.time_limit:
            self._maybe_log("time_up", "Time limit reached")

    def _apply_solar_damage(self, dt: float) -> None:
        if not self.storm_active or self.storm_window is None:
            return
        if self.destroyed_cause is not None:
            return
        shield = 2.0 if self.mods.shield else 1.0
        rate = 0.00055 * self.diff_factor / shield
        self.apply_damage(rate * dt, "solar_storm")

    def apply_damage(self, amount: float, cause: str) -> None:
        if amount <= 0.0 or self.destroyed_cause is not None:
            return
        armor = max(1.0, float(self.mods.hull_mult)) * (1.5 if self.mods.shield else 1.0)
        self.health = max(0.0, self.health - amount / armor)
        if self.health <= 0.0:
            self.destroyed_cause = cause

    # --------------------------------------------------------------- outputs
    def telemetry(self) -> Dict[str, Any]:
        r_hat, t_hat, r = local_frame(self.pos)
        v_r = float(np.dot(self.vel, r_hat))
        v_t = float(np.dot(self.vel, t_hat))
        alt = r - self.body.radius_m
        return {
            "t": round(self.time, 3),
            "pos": self.pos.tolist(),
            "vel": self.vel.tolist(),
            "altitude_m": alt,
            "radial_speed_mps": v_r,
            "tangential_speed_mps": v_t,
            "speed_mps": float(np.linalg.norm(self.vel)),
            "tilt_rad": self.tilt,
            "tilt_deg": math.degrees(self.tilt),
            "omega_rad_s": self.omega,
            "throttle": self.throttle,
            "thrust_n": self.thrust_n,
            "mass_kg": self.mass_kg,
            "fuel_fraction": self.fuel_fraction,
            "fuel_kg": sum(self.fuel),
            "stage": self.stage + 1,
            "stages_total": self.rocket.stage_count,
            "health": self.health,
            "engine_failed": self.engine_failed,
            "storm_active": self.storm_active,
            "sensor_failed": self.sensor_failed,
            "wind_active": self.wind_active,
            "on_pad": self.on_pad,
        }

    # ------------------------------------------------------ orbital elements
    def orbital_elements(self) -> Dict[str, float]:
        pos = self.pos
        vel = self.vel
        r = float(np.linalg.norm(pos))
        v2 = float(np.dot(vel, vel))
        mu = self.body.mu_m3_s2
        energy = 0.5 * v2 - mu / max(r, 1.0)
        h = float(pos[0] * vel[1] - pos[1] * vel[0])
        if energy >= -1e-6:
            return {"energy": energy, "a": float("inf"), "e": float("inf"), "periapsis_m": -1.0, "apoapsis_m": float("inf")}
        a = -mu / (2.0 * energy)
        ecc = math.sqrt(max(0.0, 1.0 + 2.0 * energy * h * h / (mu * mu)))
        periapsis = a * (1.0 - ecc) - self.body.radius_m
        apoapsis = a * (1.0 + ecc) - self.body.radius_m
        return {"energy": energy, "a": a, "e": ecc, "periapsis_m": periapsis, "apoapsis_m": apoapsis}


# ---------------------------------------------------------------------------
# Reference guidance laws (used to validate missions and place hazards)
# ---------------------------------------------------------------------------
#: Tuned ascent guidance used for the nominal trajectory (proves the generated
#: mission is solvable and gives hazard placement a realistic flight corridor).
_ASCENT_PARAMS = {
    "tau": 386.3,
    "vrmax": 138.6,
    "pitch_alt": 152_563.0,
    "pitch_pow": 0.707,
    "kr": 0.437,
    "kt": 0.12,
    "turn_alt": 87_311.0,
    "turn_pow": 0.977,
    "vertical_alt": 1_156.0,
}
_ASCENT_PARAMS_BY_ROCKET = {
    "heavy": {
        "tau": 447.0,
        "vrmax": 129.0,
        "pitch_alt": 70_178.0,
        "pitch_pow": 0.78,
        "kr": 0.78,
        "kt": 0.14,
        "turn_alt": 87_732.0,
        "turn_pow": 0.85,
        "vertical_alt": 601.0,
    }
}


def _feedback_action(sim: MissionSim, target_vr: float, target_vt: float, throttle_scale: float = 1.0,
                     tilt_limit: Optional[Tuple[float, float]] = None, throttle_mode: str = "full") -> Tuple[float, float]:
    body = sim.body
    _, _, r = local_frame(sim.pos)
    alt = r - body.radius_m
    v_r, v_t = sim.local_components()
    mu = body.mu_m3_s2
    g = mu / (r * r)
    if sim.kind == "launch" or sim.kind == "transfer":
        p = _ASCENT_PARAMS_BY_ROCKET.get(sim.rocket.key, _ASCENT_PARAMS)
        ar = p["kr"] * (target_vr - v_r) - v_t * v_t / r + g
        at = p["kt"] * (target_vt - v_t) + v_r * v_t / r
    else:
        ar = 0.9 * (target_vr - v_r) - v_t * v_t / r + g
        at = 0.35 * (target_vt - v_t) + v_r * v_t / r
    tilt = math.atan2(at, ar)
    if tilt_limit is not None:
        tilt = clamp_float(tilt, tilt_limit[0], tilt_limit[1])
    if throttle_mode == "full":
        throttle = 1.0
    else:
        stage = sim.active_stage
        if stage is None:
            return 0.0, tilt
        eff = max(1e-6, sim.engine_efficiency() * stage.thrust_n / max(sim.mass_kg, 1.0))
        accel_needed = math.hypot(ar, at) * throttle_scale
        throttle = clamp_float(accel_needed / eff, 0.0, 1.0)
        if alt < 15_000.0 and sim.kind == "landing":
            throttle = max(throttle, 0.0 if sim.kind != "landing" else 0.0)
    return throttle, tilt


def reference_action(sim: MissionSim, t: float = 0.0) -> Tuple[np.ndarray, bool]:
    """Return (normalized_action_2d, complete) for a simple hand-written pilot.

    This is not the learning policy; it proves every generated mission is
    physically solvable and provides a nominal trajectory for hazard placement.
    Action convention matches MissionEnv: [throttle (-1..1), tilt (-1..1)].
    """
    if sim.kind == "docking":
        return docking.guidance(sim.pos - sim.port, sim.vel), False
    body = sim.body
    r_hat, t_hat, r = local_frame(sim.pos)
    alt = r - body.radius_m
    v_r, v_t = sim.local_components()
    v_circ = sim.orbital_speed() * math.sqrt(1+sim.spec.target_eccentricity)
    target_alt = max(sim.target_altitude_m, 60_000.0)

    if sim.on_pad:
        throttle, tilt = 1.0, 0.0
    elif sim.kind == "landing":
        angle = math.atan2(sim.pos[1], sim.pos[0])
        angle_offset = wrap_pi(angle - math.pi / 2.0)
        g = body.mu_m3_s2 / (r * r)
        stage = sim.active_stage
        thrust_acc = 0.0
        if stage is not None:
            thrust_acc = max(0.0, sim.engine_efficiency() * stage.thrust_n / max(sim.mass_kg, 1.0))
        net_up = max(0.8, thrust_acc - g)
        target_v_t = clamp_float(0.25 * body.radius_m * angle_offset, -90.0, 90.0)
        if alt > 150.0:
            freefall = math.sqrt(2.0 * 0.45 * net_up * max(alt - 80.0, 0.0)) + 1.0
            target_v_r = -min(max(45.0, body.default_descent_mps * 2.0), freefall)
        else:
            target_v_r = -clamp_float(2.0 + 0.015 * alt, 2.0, 4.5)
        desired_dvr = clamp_float(0.85 * (target_v_r - v_r), -min(0.75 * g, 6.0), 25.0)
        a_r = desired_dvr + g - (v_t * v_t) / r
        a_t = 0.3 * (target_v_t - v_t) + (v_r * v_t) / r
        # steer mostly upward: the tilt limit keeps the thrust lifting
        tilt = clamp_float(math.atan2(a_t, max(a_r, 0.4 * abs(a_t) + 0.5)), -0.75, 0.75)
        needed = math.hypot(max(a_r, 0.0), a_t)
        throttle = clamp_float(needed / max(thrust_acc, 0.1), 0.0, 1.0)
        if a_r <= 0.0:
            throttle = 0.0
        if alt < 250.0 and v_r < target_v_r - 0.5:
            throttle = max(throttle, 0.75)
        if sim.fuel_fraction <= 0.0:
            throttle = 0.0
    elif sim.kind == "transfer":
        target_vr = clamp_float((target_alt - alt) / 170.0, -50.0, 50.0)
        throttle, tilt = _feedback_action(sim, target_vr, v_circ, tilt_limit=None, throttle_mode="track")
        if sim.fuel_fraction <= 0.0:
            throttle = 0.0
    else:
        p = _ASCENT_PARAMS_BY_ROCKET.get(sim.rocket.key, _ASCENT_PARAMS)
        target_vr = clamp_float((target_alt - alt) / p["tau"], -80.0, p["vrmax"])
        target_vt = v_circ * min(1.0, max(0.0, alt / p["pitch_alt"]) ** p["pitch_pow"])
        max_tilt = min(math.pi / 2.0, max(0.03, (alt / p["turn_alt"]) ** p["turn_pow"]) * (math.pi / 2.0))
        if alt < p["vertical_alt"]:
            max_tilt = min(max_tilt, 0.05)
        throttle, tilt = _feedback_action(
            sim, target_vr, target_vt, tilt_limit=(-0.3, max_tilt), throttle_mode="full"
        )
        if sim.fuel_fraction <= 0.0 or (sim.stage == sim.rocket.stage_count - 1 and alt > 0.9 * target_alt and v_t > 0.97 * v_circ):
            throttle, tilt = 0.0, 0.0
    action = np.array([2.0 * throttle - 1.0, assigned_tilt(tilt)], dtype=np.float64)
    return np.clip(action, -1.0, 1.0), False


def orbit_achieved(sim: MissionSim) -> bool:
    """Stable-orbit test shared by the environment and validation."""
    if sim.kind in ("landing", "docking"):
        return False
    if sim.contact is not None or sim.escaped or sim.destroyed_cause is not None:
        return False
    orb = sim.orbital_elements()
    if orb["e"] == float("inf"):
        return False
    target_alt = max(sim.target_altitude_m, 60_000.0)
    min_safe = {"earth": 100_000.0, "moon": 25_000.0, "mars": 50_000.0}[sim.body.key]
    return bool(
        orb["periapsis_m"] >= min_safe
        and orb["apoapsis_m"] == orb["apoapsis_m"]
        and abs(orb["e"] - sim.spec.target_eccentricity) <= (.08 if not sim.spec.target_eccentricity else .025)
        and abs((orb["periapsis_m"] if sim.spec.target_eccentricity else sim.altitude_m) - target_alt) <= (0.1 if sim.spec.target_eccentricity else 0.5) * target_alt
    )


def assigned_tilt(desired_tilt: float) -> float:
    """Map a desired tilt angle in radians to the policy's [-1, 1] action."""
    return max(-1.0, min(1.0, desired_tilt / math.pi))


def clamp_float(value: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, value))
