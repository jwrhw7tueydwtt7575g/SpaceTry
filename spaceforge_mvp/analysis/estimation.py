"""Bounded attitude MEKF and orbit EKF for analysis and education.

Uses scalar-first Hamilton quaternions (body-to-inertial) matching
``spaceforge_mvp.analysis.frames`` and observation formats matching
``spaceforge_mvp.analysis.sensors.measure``.

This module is a software analysis aid only. It does not model sensor latency,
time-tag drift, fault detection/isolation beyond optional Mahalanobis gating,
correlated noise, flexible-body coupling, radiation upsets or flight-qualified
navigation integrity.
"""

from __future__ import annotations

import math
from dataclasses import replace
from typing import Any, Dict, Iterable, Mapping

import numpy as np

from .config import Config
from .constants import BODIES_3D
from .forces import Analytic, gravity, magnetic
from .frames import J2000, matrix, multiply, unit, utc
from .missions import simulate
from .sensors import measure

NOTICE = "Decision support only. Not flight certification or operational navigation."
ASSUMPTIONS = [
    "Scalar-first Hamilton body-to-inertial quaternions matching analysis.frames.",
    "White Gaussian uncorrelated measurement and process noise.",
    "Known spacecraft epoch, Sun vector and geomagnetic dipole field during attitude updates.",
    "No time-tag error, sensor misalignment, latency or colored bias instability.",
    "Two-body (or optional zonal J2) force model inside the orbit EKF; unmodeled perturbations enter as white acceleration process noise.",
    "Bounded sample counts and durations; not a real-time or flight-qualified navigation filter.",
]


def _num(value: Any, name: str, lo: float, hi: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite number")
    result = float(value)
    if not math.isfinite(result) or not lo <= result <= hi:
        raise ValueError(f"{name} must be in [{lo}, {hi}]")
    return result


def _int(value: Any, name: str, lo: int, hi: int) -> int:
    if type(value) is not int or not lo <= value <= hi:
        raise ValueError(f"{name} must be an integer in [{lo}, {hi}]")
    return value


def _vec(value: Any, name: str, size: int) -> np.ndarray:
    if not isinstance(value, (list, tuple, np.ndarray)):
        raise ValueError(f"{name} must be a numeric sequence")
    try:
        arr = np.asarray(value, dtype=float)
    except (TypeError, ValueError, OverflowError):
        raise ValueError(f"{name} must be numeric") from None
    if arr.shape != (size,) or not np.isfinite(arr).all():
        raise ValueError(f"{name} must be a finite length-{size} vector")
    return arr.copy()


def _skew(v: np.ndarray) -> np.ndarray:
    x, y, z = v
    return np.array([[0.0, -z, y], [z, 0.0, -x], [-y, x, 0.0]], dtype=float)


def _quat_conj(q: np.ndarray) -> np.ndarray:
    return np.array([q[0], -q[1], -q[2], -q[3]], dtype=float)


def quaternion_error_angle_rad(q_true: np.ndarray, q_est: np.ndarray) -> float:
    """Shortest principal rotation angle (rad) between two unit quaternions."""
    qt = unit(_vec(q_true, "q_true", 4))
    qe = unit(_vec(q_est, "q_est", 4))
    dot = float(np.clip(abs(np.dot(qt, qe)), 0.0, 1.0))
    return float(2.0 * math.acos(dot))


def _is_psd(mat: np.ndarray, tol: float = 1e-12) -> bool:
    if not np.isfinite(mat).all():
        return False
    if not np.allclose(mat, mat.T, atol=1e-10, rtol=1e-8):
        return False
    eigs = np.linalg.eigvalsh(0.5 * (mat + mat.T))
    return bool(float(eigs[0]) >= -tol)


def _joseph_update(
    P: np.ndarray,
    H: np.ndarray,
    R: np.ndarray,
    residual: np.ndarray,
    max_nis: float | None = None,
) -> tuple[np.ndarray, np.ndarray, float, bool]:
    """Joseph-form Kalman update returning (dx, P_new, nis, accepted)."""
    S = H @ P @ H.T + R
    S = 0.5 * (S + S.T)
    try:
        S_inv_r = np.linalg.solve(S, residual)
        nis = float(residual @ S_inv_r)
    except np.linalg.LinAlgError:
        return np.zeros(P.shape[0]), P, float("nan"), False
    if not math.isfinite(nis) or nis < 0.0:
        return np.zeros(P.shape[0]), P, float("nan"), False
    if max_nis is not None and nis > max_nis:
        return np.zeros(P.shape[0]), P, nis, False
    K = np.linalg.solve(S, H @ P).T
    dx = K @ residual
    if not np.isfinite(dx).all():
        return np.zeros(P.shape[0]), P, nis, False
    I_KH = np.eye(P.shape[0]) - K @ H
    P_new = I_KH @ P @ I_KH.T + K @ R @ K.T
    P_new = 0.5 * (P_new + P_new.T)
    return dx, P_new, nis, True


def _validate_dropouts(dropouts: Iterable[Mapping[str, Any]] | None) -> list[dict[str, Any]]:
    if dropouts is None:
        return []
    items = list(dropouts)
    if len(items) > 16:
        raise ValueError("At most 16 dropout windows are allowed")
    cleaned = []
    allowed_sensors = {"imu", "star", "sun", "mag", "gnss"}
    for entry in items:
        if not isinstance(entry, Mapping):
            raise ValueError("Each dropout entry must be an object")
        if set(entry) - {"sensor", "start_s", "end_s"}:
            raise ValueError("Unexpected dropout field")
        sensor = entry.get("sensor")
        if sensor not in allowed_sensors:
            raise ValueError("Unknown dropout sensor")
        start_s = _num(entry.get("start_s"), "start_s", 0.0, 172800.0)
        end_s = _num(entry.get("end_s"), "end_s", 0.0, 172800.0)
        if end_s < start_s:
            raise ValueError("dropout end_s must be >= start_s")
        cleaned.append(dict(sensor=sensor, start_s=start_s, end_s=end_s))
    return cleaned


def _sensor_dropped(sensor: str, t_s: float, dropouts: list[dict[str, Any]]) -> bool:
    return any(
        d["sensor"] == sensor and d["start_s"] <= t_s <= d["end_s"]
        for d in dropouts
    )


class AttitudeMEKF:
    """6-error-state Multiplicative EKF estimating [quaternion, gyro_bias]."""

    def __init__(
        self,
        q0: Any,
        bias0: Any = (0.0, 0.0, 0.0),
        att_sigma0_rad: float = 0.1,
        bias_sigma0_rad_s: float = 0.01,
        gyro_sigma_rad_s: float = 1e-4,
        bias_walk_sigma: float = 1e-6,
        max_nis: float | None = None,
    ):
        self.q = unit(_vec(q0, "q0", 4))
        self.bias = _vec(bias0, "bias0", 3)
        att0 = _num(att_sigma0_rad, "att_sigma0_rad", 1e-9, 10.0)
        b0 = _num(bias_sigma0_rad_s, "bias_sigma0_rad_s", 1e-12, 1.0)
        self.gyro_sigma = _num(gyro_sigma_rad_s, "gyro_sigma_rad_s", 0.0, 1.0)
        self.bias_walk_sigma = _num(bias_walk_sigma, "bias_walk_sigma", 0.0, 1.0)
        self.max_nis = (
            None if max_nis is None else _num(max_nis, "max_nis", 1e-6, 1e6)
        )
        self.P = np.diag([att0**2] * 3 + [b0**2] * 3)

    def predict(self, gyro_rad_s: Any | None, dt: float) -> None:
        dt = _num(dt, "dt", 0.0, 60.0)
        if dt == 0.0:
            return
        if gyro_rad_s is None:
            # No IMU sample: inflate attitude uncertainty conservatively and hold q.
            q_att = max(self.gyro_sigma**2, 1e-6) * dt
            q_bias = (self.bias_walk_sigma**2) * dt
            self.P = self.P + np.diag([q_att] * 3 + [q_bias] * 3)
            self.P = 0.5 * (self.P + self.P.T)
            return
        omega = _vec(gyro_rad_s, "gyro_rad_s", 3) - self.bias
        omega_norm = float(np.linalg.norm(omega))
        steps = max(1, min(64, int(math.ceil(max(omega_norm * dt, 1e-12) / 0.05))))
        h = dt / steps
        for _ in range(steps):
            dq = np.array([1.0, 0.5 * omega[0] * h, 0.5 * omega[1] * h, 0.5 * omega[2] * h])
            self.q = unit(multiply(self.q, dq))
            F = np.zeros((6, 6), dtype=float)
            F[:3, :3] = -_skew(omega)
            F[:3, 3:] = -np.eye(3)
            Phi = np.eye(6) + F * h + 0.5 * (F @ F) * (h * h)
            sg2 = self.gyro_sigma**2
            sb2 = self.bias_walk_sigma**2
            Q = np.zeros((6, 6), dtype=float)
            Q[:3, :3] = (sg2 * h + (sb2 * h**3) / 3.0) * np.eye(3)
            Q[:3, 3:] = -0.5 * sb2 * h * h * np.eye(3)
            Q[3:, :3] = Q[:3, 3:]
            Q[3:, 3:] = sb2 * h * np.eye(3)
            self.P = Phi @ self.P @ Phi.T + Q
            self.P = 0.5 * (self.P + self.P.T)

    def _inject(self, dx: np.ndarray) -> None:
        dtheta = dx[:3]
        dbias = dx[3:]
        self.q = unit(multiply(self.q, np.array([1.0, 0.5 * dtheta[0], 0.5 * dtheta[1], 0.5 * dtheta[2]])))
        self.bias = self.bias + dbias

    def update_star(self, q_meas: Any | None, sigma_rad: float) -> Dict[str, Any]:
        if q_meas is None:
            return dict(sensor="star", accepted=False, dropped=True, residual_norm=None, nis=None)
        sigma = _num(sigma_rad, "sigma_rad", 1e-9, 1.0)
        qm = unit(_vec(q_meas, "q_meas", 4))
        if float(np.dot(self.q, qm)) < 0.0:
            qm = -qm
        q_err = multiply(_quat_conj(self.q), qm)
        sign = 1.0 if q_err[0] >= 0.0 else -1.0
        residual = 2.0 * sign * q_err[1:4]
        H = np.zeros((3, 6), dtype=float)
        H[:3, :3] = np.eye(3)
        R = (sigma**2) * np.eye(3)
        dx, P_new, nis, ok = _joseph_update(self.P, H, R, residual, self.max_nis)
        if ok:
            self.P = P_new
            self._inject(dx)
        return dict(
            sensor="star",
            accepted=ok,
            dropped=False,
            residual_norm=float(np.linalg.norm(residual)),
            nis=None if not math.isfinite(nis) else float(nis),
        )

    def update_vector(
        self,
        sensor: str,
        meas_body: Any | None,
        ref_inertial: Any,
        sigma: float,
    ) -> Dict[str, Any]:
        if meas_body is None:
            return dict(sensor=sensor, accepted=False, dropped=True, residual_norm=None, nis=None)
        s = _num(sigma, "sigma", 1e-12, 1e3)
        z = _vec(meas_body, "meas_body", 3)
        ref = _vec(ref_inertial, "ref_inertial", 3)
        if float(np.linalg.norm(ref)) < 1e-15:
            return dict(sensor=sensor, accepted=False, dropped=True, residual_norm=None, nis=None)
        z_pred = matrix(self.q).T @ ref
        residual = z - z_pred
        H = np.zeros((3, 6), dtype=float)
        H[:3, :3] = _skew(z_pred)
        R = (s**2) * np.eye(3)
        dx, P_new, nis, ok = _joseph_update(self.P, H, R, residual, self.max_nis)
        if ok:
            self.P = P_new
            self._inject(dx)
        return dict(
            sensor=sensor,
            accepted=ok,
            dropped=False,
            residual_norm=float(np.linalg.norm(residual)),
            nis=None if not math.isfinite(nis) else float(nis),
        )

    def sigma_bounds(self) -> Dict[str, list[float]]:
        diag = np.maximum(np.diag(self.P), 0.0)
        return dict(
            attitude_1sigma_rad=np.sqrt(diag[:3]).tolist(),
            bias_1sigma_rad_s=np.sqrt(diag[3:]).tolist(),
        )


class OrbitEKF:
    """6-state Cartesian orbit EKF [r_m, v_mps] with optional zonal J2."""

    def __init__(
        self,
        state0: Any,
        body: str = "earth",
        degree: int = 0,
        pos_sigma0_m: float = 50.0,
        vel_sigma0_mps: float = 0.5,
        accel_sigma_mps2: float = 1e-4,
        max_nis: float | None = None,
    ):
        if body not in ("earth", "moon", "mars"):
            raise ValueError("Unsupported central body")
        if type(degree) is not int or degree not in (0, 2):
            raise ValueError("OrbitEKF supports gravity degree 0 or 2")
        self.body_key = body
        self.body = BODIES_3D[body]
        self.degree = degree
        self.x = _vec(state0, "state0", 6)
        if float(np.linalg.norm(self.x[:3])) <= 0.0:
            raise ValueError("Initial orbital radius must be positive")
        p0 = _num(pos_sigma0_m, "pos_sigma0_m", 1e-6, 1e7)
        v0 = _num(vel_sigma0_mps, "vel_sigma0_mps", 1e-9, 1e5)
        self.accel_sigma = _num(accel_sigma_mps2, "accel_sigma_mps2", 0.0, 10.0)
        self.max_nis = (
            None if max_nis is None else _num(max_nis, "max_nis", 1e-6, 1e6)
        )
        self.P = np.diag([p0**2] * 3 + [v0**2] * 3)

    def _accel(self, r: np.ndarray) -> np.ndarray:
        return gravity(r, self.body, self.degree)[0]

    def _gravity_jacobian(self, r: np.ndarray) -> np.ndarray:
        if self.degree == 0:
            d = float(np.linalg.norm(r))
            u = r / d
            return (self.body.mu / d**3) * (3.0 * np.outer(u, u) - np.eye(3))
        eps = 1.0
        jac = np.zeros((3, 3), dtype=float)
        for j in range(3):
            step = np.zeros(3)
            step[j] = eps
            jac[:, j] = (self._accel(r + step) - self._accel(r - step)) / (2.0 * eps)
        return jac

    def _deriv(self, state: np.ndarray) -> np.ndarray:
        return np.r_[state[3:], self._accel(state[:3])]

    def predict(self, dt: float) -> None:
        dt = _num(dt, "dt", 0.0, 600.0)
        if dt == 0.0:
            return
        steps = max(1, min(64, int(math.ceil(dt / 10.0))))
        h = dt / steps
        for _ in range(steps):
            x = self.x
            F = np.zeros((6, 6), dtype=float)
            F[:3, 3:] = np.eye(3)
            F[3:, :3] = self._gravity_jacobian(x[:3])
            k1 = self._deriv(x)
            k2 = self._deriv(x + 0.5 * h * k1)
            k3 = self._deriv(x + 0.5 * h * k2)
            k4 = self._deriv(x + h * k3)
            self.x = x + (h / 6.0) * (k1 + 2.0 * k2 + 2.0 * k3 + k4)
            Phi = np.eye(6) + F * h + 0.5 * (F @ F) * (h * h)
            sa2 = self.accel_sigma**2
            Q = np.zeros((6, 6), dtype=float)
            Q[:3, :3] = (sa2 * h**3 / 3.0) * np.eye(3)
            Q[:3, 3:] = (sa2 * h**2 / 2.0) * np.eye(3)
            Q[3:, :3] = Q[:3, 3:]
            Q[3:, 3:] = (sa2 * h) * np.eye(3)
            self.P = Phi @ self.P @ Phi.T + Q
            self.P = 0.5 * (self.P + self.P.T)

    def update_gnss(
        self,
        meas: Any | None,
        pos_sigma_m: float,
        vel_sigma_mps: float,
    ) -> Dict[str, Any]:
        if meas is None:
            return dict(sensor="gnss", accepted=False, dropped=True, residual_pos_m=None, residual_vel_mps=None, nis=None)
        ps = _num(pos_sigma_m, "pos_sigma_m", 1e-6, 1e6)
        vs = _num(vel_sigma_mps, "vel_sigma_mps", 1e-9, 1e4)
        z = _vec(meas, "meas", 6)
        residual = z - self.x
        H = np.eye(6, dtype=float)
        R = np.diag([ps**2] * 3 + [vs**2] * 3)
        dx, P_new, nis, ok = _joseph_update(self.P, H, R, residual, self.max_nis)
        if ok:
            self.P = P_new
            self.x = self.x + dx
            if not np.isfinite(self.x).all():
                raise ValueError("OrbitEKF state diverged")
        return dict(
            sensor="gnss",
            accepted=ok,
            dropped=False,
            residual_pos_m=float(np.linalg.norm(residual[:3])),
            residual_vel_mps=float(np.linalg.norm(residual[3:])),
            nis=None if not math.isfinite(nis) else float(nis),
        )

    def sigma_bounds(self) -> Dict[str, list[float]]:
        diag = np.maximum(np.diag(self.P), 0.0)
        return dict(
            position_1sigma_m=np.sqrt(diag[:3]).tolist(),
            velocity_1sigma_mps=np.sqrt(diag[3:]).tolist(),
        )


def run_attitude_mekf(
    config: Config,
    sample_count: int = 60,
    seed: int = 7,
    gyro_sigma_rad_s: float = 1e-4,
    gyro_bias_rad_s: Iterable[float] = (0.002, -0.001, 0.0015),
    star_sigma_rad: float = 2e-5,
    sun_sigma: float = 0.001,
    mag_sigma_t: float = 1e-7,
    initial_att_error_rad: float = 0.05,
    dropout_windows: Iterable[Mapping[str, Any]] | None = None,
    use_star: bool = True,
    use_sun: bool = True,
    use_mag: bool = True,
    max_nis: float | None = None,
) -> Dict[str, Any]:
    """Run a deterministic truth-vs-MEKF experiment on simulated spacecraft motion."""
    if config.duration > 3600.0:
        raise ValueError("Attitude estimation demo duration must be <= 3600 s")
    samples = _int(sample_count, "sample_count", 5, 2000)
    seed_i = _int(seed, "seed", 0, 2**32 - 1)
    g_sig = _num(gyro_sigma_rad_s, "gyro_sigma_rad_s", 1e-9, 0.1)
    bias_true = _vec(list(gyro_bias_rad_s), "gyro_bias_rad_s", 3)
    st_sig = _num(star_sigma_rad, "star_sigma_rad", 1e-8, 0.5)
    su_sig = _num(sun_sigma, "sun_sigma", 1e-6, 0.5)
    mg_sig = _num(mag_sigma_t, "mag_sigma_t", 1e-10, 1e-3)
    init_err = _num(initial_att_error_rad, "initial_att_error_rad", 0.0, 1.0)
    dropouts = _validate_dropouts(dropout_windows)
    for flag_name, flag_val in (("use_star", use_star), ("use_sun", use_sun), ("use_mag", use_mag)):
        if type(flag_val) is not bool:
            raise ValueError(f"{flag_name} must be boolean")
    if not (use_star or use_sun or use_mag):
        raise ValueError("Enable at least one attitude sensor")
    if use_mag and config.body != "earth":
        raise ValueError("Geomagnetic field model is available for Earth only")

    sim = simulate(config, history_samples=samples)
    rows = sim["history"]
    if len(rows) < 2:
        raise ValueError("Simulation returned insufficient history")
    b = BODIES_3D[config.body]
    ep = Analytic()
    days0 = (utc(config.epoch) - J2000).total_seconds() / 86400.0
    rng = np.random.default_rng(seed_i)
    craft = config.craft()
    # Apply deterministic initial attitude perturbation about +Z body axis.
    q_truth0 = unit(np.asarray(rows[0]["q"], dtype=float))
    q_pert = np.array([math.cos(0.5 * init_err), 0.0, 0.0, math.sin(0.5 * init_err)])
    q_est0 = unit(multiply(q_truth0, q_pert))
    ekf = AttitudeMEKF(
        q0=q_est0,
        bias0=np.zeros(3),
        att_sigma0_rad=max(0.05, 2.0 * init_err),
        bias_sigma0_rad_s=max(0.005, 2.0 * float(np.linalg.norm(bias_true))),
        gyro_sigma_rad_s=g_sig,
        bias_walk_sigma=1e-6,
        max_nis=max_nis,
    )
    sensor_craft = replace(craft, gyro_sigma=g_sig, gyro_bias=0.0)
    history = []
    psd_ok = True
    dropped_counts = {"imu": 0, "star": 0, "sun": 0, "mag": 0}
    prev_t = float(rows[0]["t"])

    for idx, row in enumerate(rows):
        t = float(row["t"])
        dt = t - prev_t
        prev_t = t
        r_true = np.asarray(row["r"], dtype=float)
        v_true = np.asarray(row["v"], dtype=float)
        q_true = unit(np.asarray(row["q"], dtype=float))
        w_true = np.asarray(row["omega"], dtype=float)
        sun_i = ep.position("sun", config.body, days0 + t / 86400.0)
        field_i = magnetic(r_true, b, config.equator_t)
        state = np.zeros(19, dtype=float)
        state[:3] = r_true
        state[3:6] = v_true
        state[6:10] = q_true
        state[10:13] = w_true
        # Use finer resolution for mag so 1e-8..1e-7 T fields are not zeroed out.
        obs = measure(state, sun_i, field_i, rng, sensor_craft, resolution=1e-9)
        obs["imu"] = obs["imu"] + bias_true
        for name in ("imu", "star", "sun", "mag"):
            if _sensor_dropped(name, t, dropouts):
                obs[name] = None
                dropped_counts[name] += 1
        if idx > 0:
            ekf.predict(obs["imu"], dt)
        updates = []
        if use_star:
            updates.append(ekf.update_star(obs["star"], st_sig))
        if use_sun:
            updates.append(
                ekf.update_vector("sun", obs["sun"], unit(sun_i - r_true), su_sig)
            )
        if use_mag:
            updates.append(ekf.update_vector("mag", obs["mag"], field_i, mg_sig))
        psd_ok = psd_ok and _is_psd(ekf.P)
        att_err_rad = quaternion_error_angle_rad(q_true, ekf.q)
        bias_err = float(np.linalg.norm(bias_true - ekf.bias))
        bounds = ekf.sigma_bounds()
        history.append(
            dict(
                t=t,
                attitude_error_deg=math.degrees(att_err_rad),
                bias_error_rad_s=bias_err,
                attitude_3sigma_deg=math.degrees(3.0 * float(np.linalg.norm(bounds["attitude_1sigma_rad"]))),
                bias_3sigma_rad_s=3.0 * float(np.linalg.norm(bounds["bias_1sigma_rad_s"])),
                updates=updates,
            )
        )

    final_err = history[-1]["attitude_error_deg"]
    return dict(
        filter="attitude_mekf",
        sample_count=len(history),
        initial_attitude_error_deg=history[0]["attitude_error_deg"],
        final_attitude_error_deg=final_err,
        max_attitude_error_deg=max(h["attitude_error_deg"] for h in history),
        final_bias_error_rad_s=history[-1]["bias_error_rad_s"],
        covariance_psd_all_steps=psd_ok,
        dropped_counts=dropped_counts,
        final_sigma_bounds=ekf.sigma_bounds(),
        history=history,
        assumptions=list(ASSUMPTIONS),
        notice=NOTICE,
    )


def run_orbit_ekf(
    config: Config,
    sample_count: int = 60,
    seed: int = 7,
    pos_sigma_m: float = 10.0,
    vel_sigma_mps: float = 0.1,
    accel_sigma_mps2: float = 1e-4,
    initial_pos_error_m: float = 200.0,
    initial_vel_error_mps: float = 0.5,
    dropout_windows: Iterable[Mapping[str, Any]] | None = None,
    max_nis: float | None = None,
) -> Dict[str, Any]:
    """Run a deterministic truth-vs-OrbitEKF experiment using noisy GNSS fixes."""
    if config.mission not in ("leo", "meo", "geo", "orbit"):
        raise ValueError("OrbitEKF supports unforced orbital missions only")
    if config.duration > 86400.0:
        raise ValueError("Orbit estimation demo duration must be <= 86400 s")
    samples = _int(sample_count, "sample_count", 5, 2000)
    seed_i = _int(seed, "seed", 0, 2**32 - 1)
    p_sig = _num(pos_sigma_m, "pos_sigma_m", 0.01, 1e5)
    v_sig = _num(vel_sigma_mps, "vel_sigma_mps", 1e-4, 1e3)
    a_sig = _num(accel_sigma_mps2, "accel_sigma_mps2", 0.0, 1.0)
    init_p = _num(initial_pos_error_m, "initial_pos_error_m", 0.0, 1e5)
    init_v = _num(initial_vel_error_mps, "initial_vel_error_mps", 0.0, 1e3)
    dropouts = _validate_dropouts(dropout_windows)

    sim = simulate(config, history_samples=samples)
    rows = sim["history"]
    if len(rows) < 2:
        raise ValueError("Simulation returned insufficient history")
    rng = np.random.default_rng(seed_i)
    truth0 = np.r_[rows[0]["r"], rows[0]["v"]]
    est0 = truth0 + np.array([init_p, 0.0, 0.0, 0.0, init_v, 0.0])
    ekf_degree = 2 if config.degree >= 2 else 0
    ekf = OrbitEKF(
        state0=est0,
        body=config.body,
        degree=ekf_degree,
        pos_sigma0_m=max(p_sig, 2.0 * init_p, 1.0),
        vel_sigma0_mps=max(v_sig, 2.0 * init_v, 0.01),
        accel_sigma_mps2=a_sig,
        max_nis=max_nis,
    )
    history = []
    psd_ok = True
    dropped = 0
    prev_t = float(rows[0]["t"])

    for idx, row in enumerate(rows):
        t = float(row["t"])
        dt = t - prev_t
        prev_t = t
        truth = np.r_[row["r"], row["v"]]
        if idx > 0:
            ekf.predict(dt)
        if _sensor_dropped("gnss", t, dropouts):
            meas = None
            dropped += 1
        else:
            meas = truth + np.r_[
                rng.normal(0.0, p_sig, 3),
                rng.normal(0.0, v_sig, 3),
            ]
        upd = ekf.update_gnss(meas, p_sig, v_sig)
        psd_ok = psd_ok and _is_psd(ekf.P)
        err = truth - ekf.x
        bounds = ekf.sigma_bounds()
        history.append(
            dict(
                t=t,
                position_error_m=float(np.linalg.norm(err[:3])),
                velocity_error_mps=float(np.linalg.norm(err[3:])),
                position_3sigma_m=3.0 * float(np.linalg.norm(bounds["position_1sigma_m"])),
                velocity_3sigma_mps=3.0 * float(np.linalg.norm(bounds["velocity_1sigma_mps"])),
                update=upd,
            )
        )

    return dict(
        filter="orbit_ekf",
        gravity_degree_in_filter=ekf_degree,
        sample_count=len(history),
        initial_position_error_m=history[0]["position_error_m"],
        final_position_error_m=history[-1]["position_error_m"],
        final_velocity_error_mps=history[-1]["velocity_error_mps"],
        max_position_error_m=max(h["position_error_m"] for h in history),
        covariance_psd_all_steps=psd_ok,
        dropped_count=dropped,
        final_sigma_bounds=ekf.sigma_bounds(),
        history=history,
        assumptions=list(ASSUMPTIONS),
        notice=NOTICE,
    )


def parse_estimation_request(kind: str, data: Mapping[str, Any]) -> Dict[str, Any]:
    """Validate a bounded JSON request for attitude/orbit estimation routes."""
    if kind not in ("attitude", "orbit"):
        raise ValueError("Unknown estimation kind")
    if not isinstance(data, Mapping):
        raise ValueError("Request must be an object")
    common = {"config", "sample_count", "seed", "dropout_windows", "max_nis"}
    extra = (
        {
            "gyro_sigma_rad_s",
            "gyro_bias_rad_s",
            "star_sigma_rad",
            "sun_sigma",
            "mag_sigma_t",
            "initial_att_error_rad",
            "use_star",
            "use_sun",
            "use_mag",
        }
        if kind == "attitude"
        else {
            "pos_sigma_m",
            "vel_sigma_mps",
            "accel_sigma_mps2",
            "initial_pos_error_m",
            "initial_vel_error_mps",
        }
    )
    if set(data) - (common | extra):
        raise ValueError("Unexpected estimation field")
    raw_cfg = data.get("config")
    if not isinstance(raw_cfg, Mapping):
        raise ValueError("config must be an object")
    cfg = Config(**dict(raw_cfg))
    kwargs = {k: v for k, v in data.items() if k != "config"}
    kwargs["config"] = cfg
    return kwargs
