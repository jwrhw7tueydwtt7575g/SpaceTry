"""Offline Apophis flyby study using a pinned geocentric JPL solution."""

import hashlib
import json
from functools import lru_cache
from pathlib import Path

import numpy as np

SHA256 = "c5e0fd240b5cffc1eb0b5f98a8d247a9d5e19156d9fa9e41c3ce4705b55a0afd"
AU_KM = 149597870.7
MU_EARTH = 398600.435507
NOTICE = "Decision support only. Not flight certification."


def interpolate(left, right, u, dt):
    """Cubic Hermite position and its time derivative, with u in [0,1]."""
    a = left[:3]
    b = left[3:] * dt
    diff = right[:3] - a
    c = 3 * diff - 2 * b - right[3:] * dt
    d = b + right[3:] * dt - 2 * diff
    return a + u * (b + u * (c + u * d)), (b + u * (2 * c + 3 * u * d)) / dt


def closest(states, dt):
    """Refine the unique inward-to-outward transition of this short arc."""
    radial = np.sum(states[:, :3] * states[:, 3:], axis=1)
    if not (radial[0] < 0 < radial[-1] and np.all(np.diff(radial) > 0)):
        raise ValueError("Expected a bracketed single encounter")
    i = int(np.searchsorted(radial, 0)) - 1
    low, high = 0.0, 1.0
    for _ in range(48):
        u = (low + high) / 2
        pos, vel = interpolate(states[i], states[i + 1], u, dt)
        if pos @ vel < 0:
            low = u
        else:
            high = u
    return (i + u) * dt, float(np.linalg.norm(pos)), float(np.linalg.norm(vel))


def propagate(state, dt):
    """Earth point mass RK4 in km and seconds."""

    def rhs(y):
        r = y[:3]
        return np.concatenate((y[3:], -MU_EARTH * r / np.linalg.norm(r) ** 3))

    k1 = rhs(state)
    k2 = rhs(state + dt * k1 / 2)
    k3 = rhs(state + dt * k2 / 2)
    k4 = rhs(state + dt * k3)
    return state + dt * (k1 + 2 * k2 + 2 * k3 + k4) / 6


@lru_cache(maxsize=1)
def apophis():
    source = Path(__file__).with_name("apophis.json")
    if source.is_symlink() or not source.is_file() or source.stat().st_size > 32768:
        raise ValueError("Invalid encounter fixture")
    raw = source.read_bytes()
    if hashlib.sha256(raw).hexdigest() != SHA256:
        raise ValueError("Encounter fixture digest mismatch")
    data = json.loads(raw)
    cad = data["cad"]
    reference = dict(zip(cad["fields"], cad["data"][0], strict=True))
    vectors = np.asarray(data["vectors"])
    if (
        vectors.shape != (31, 7)
        or not np.isfinite(vectors).all()
        or not np.allclose(np.diff(vectors[:, 0]) * 86400, 60, rtol=0, atol=0.0002)
        or reference["orbit_id"] != data["orbit_id"]
        or reference["des"] != "99942"
    ):
        raise ValueError("Incompatible orbit or epochs")
    states = vectors[:, 1:]
    t, r, v = closest(states, 60.0)
    coarse = closest(states[::2], 120.0)
    prediction = states[0].copy()
    samples = []
    for i, state in enumerate(states):
        if i:
            for _ in range(6):
                prediction = propagate(prediction, 10.0)
        samples.append(
            dict(
                elapsed_s=i * 60,
                range_km=float(np.linalg.norm(state[:3])),
                speed_km_s=float(np.linalg.norm(state[3:])),
                position_error_m=float(
                    np.linalg.norm(prediction[:3] - state[:3]) * 1000
                ),
            )
        )
    return dict(
        notice=NOTICE,
        source=data,
        fixture_sha256=SHA256,
        epoch="2029-04-13 21:30:00 TDB",
        tca_s=t,
        range_km=r,
        speed_km_s=v,
        cad_range_km=float(reference["dist"]) * AU_KM,
        cad_3sigma_km=[float(reference[k]) * AU_KM for k in ("dist_min", "dist_max")],
        range_difference_m=(r - float(reference["dist"]) * AU_KM) * 1000,
        time_difference_s=t - (float(reference["jd"]) - vectors[0, 0]) * 86400,
        speed_difference_mps=(v - float(reference["v_rel"])) * 1000,
        cadence_difference_m=(r - coarse[1]) * 1000,
        max_position_error_m=max(s["position_error_m"] for s in samples),
        samples=samples,
        assumptions=[
            "Earth-center geometric vectors in ICRF. Time offsets use TDB, not UTC.",
            "Cubic Hermite interpolation over 60 s samples. Cadence sensitivity uses 120 s samples.",
            "Earth point-mass RK4 uses 10 s steps from the first Horizons state. No oblateness, third bodies or nongravitational forces.",
            "Horizons and CAD share JPL solution 220. Agreement tests consistency only. No spacecraft trajectory, encounter covariance or collision probability.",
        ],
    )
