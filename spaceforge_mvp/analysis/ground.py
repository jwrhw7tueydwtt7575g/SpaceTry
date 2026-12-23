"""Ground-station access geometry and sampled pass planning.

The model uses a spherical body, geocentric ground station latitude/longitude,
idealized body rotation (USNO GMST for Earth, constant spin for Moon/Mars) and
the same analytic ephemeris/provider options as the analysis engine. It is a
design and teaching aid; operational pass prediction needs precise Earth
orientation, terrain, antenna masks and a validated orbit determination.
"""

from __future__ import annotations

import math
import re
from typing import Any, Dict, Iterable, Mapping

import numpy as np

from .config import Config
from .constants import BODIES_3D, C
from .design import BOLTZMANN_DBW_PER_K_HZ, link_budget
from .frames import J2000, gmst, rz, utc
from .missions import simulate

NOTICE = "Ground-station access aid only. Not flight certification or operational pass prediction."
CONTACT_NOTICE = "Decision support only. Not flight certification or operational contact scheduling."
NETWORK_NOTICE = "Decision support only. Not flight certification or operational network scheduling."
STATION_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,32}$")
NETWORK_ASSUMPTIONS = [
    "Spherical body and geocentric ground-station coordinates.",
    "Idealized body rotation: USNO GMST for Earth, constant spin for Moon/Mars.",
    "Free-space path loss only (ITU-R P.525 form); no rain, atmospheric attenuation, scintillation, Doppler, interference or polarization loss unless included in other_losses_db.",
    "Single spacecraft communication link active at a time with a fixed minimum handover_s gap between consecutive contacts.",
    "Deterministic greedy priority scheduling (not a globally optimal MILP/dynamic-programming schedule).",
    "No antenna slew limits, acquisition/sync overhead beyond handover_s, onboard storage buffer limits or adaptive coding/modulation.",
    "Linear interpolation between sampled trajectory points for mask, link-closure and trim boundaries.",
]
CONTACT_ASSUMPTIONS = [
    "Spherical body and geocentric ground-station coordinates.",
    "Idealized body rotation: USNO GMST for Earth, constant spin for Moon/Mars.",
    "Free-space path loss only (ITU-R P.525 form).",
    "Ideal continuous antenna pointing and tracking with no slew limits.",
    "Constant elevation mask only; no terrain, building or horizon obstruction.",
    "No rain fade, atmospheric attenuation, scintillation, Doppler, interference or polarization loss unless included in other_losses_db.",
    "Constant data rate with no adaptive coding/modulation, framing overhead or acquisition/sync time.",
    "Linear interpolation between sampled trajectory points for mask and link-closure crossings.",
]


def _num(value: Any, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite number")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"{name} must be finite")
    return result


def _unit_vec(value: Any, name: str) -> np.ndarray:
    if not isinstance(value, (list, tuple, np.ndarray)) or len(value) != 3:
        raise ValueError(f"{name} must contain three numbers")
    arr = np.asarray(value, dtype=float)
    if not np.isfinite(arr).all() or np.linalg.norm(arr) < 1e-15:
        raise ValueError(f"{name} must be a finite nonzero vector")
    return arr


def _rotation_angle(body: str, utc_days: float, t_s: float) -> float:
    if body not in BODIES_3D or body not in ("earth", "moon", "mars"):
        raise ValueError("Unsupported ground-station body")
    b = BODIES_3D[body]
    return (gmst(utc_days) if body == "earth" else 0.0) + b.spin * t_s


def _station_basis(
    lat_deg: float,
    lon_deg: float,
    body_radius_m: float,
    angle_rad: float,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    lat = math.radians(lat_deg)
    lon = math.radians(lon_deg)
    cl, sl = math.cos(lat), math.sin(lat)
    co, so = math.cos(lon), math.sin(lon)
    site_ecef = body_radius_m * np.array([cl * co, cl * so, sl])
    east_ecef = np.array([-so, co, 0.0])
    north_ecef = np.array([-sl * co, -sl * so, cl])
    up_ecef = np.array([cl * co, cl * so, sl])
    rot = rz(angle_rad)
    return rot @ site_ecef, rot @ east_ecef, rot @ north_ecef, rot @ up_ecef


def topocentric(
    satellite_m: Any,
    angle_rad: float,
    station_lat_deg: float,
    station_lon_deg: float,
    body_radius_m: float,
) -> Dict[str, float]:
    """Topocentric elevation, azimuth and slant range for one instant."""
    sat = _unit_vec(satellite_m, "satellite_m")
    lat = _num(station_lat_deg, "station_lat_deg")
    lon = _num(station_lon_deg, "station_lon_deg")
    radius = _num(body_radius_m, "body_radius_m")
    angle = _num(angle_rad, "angle_rad")
    if not -90 <= lat <= 90:
        raise ValueError("station_lat_deg must be in [-90, 90]")
    if not -180 <= lon <= 180:
        raise ValueError("station_lon_deg must be in [-180, 180]")
    if radius <= 0:
        raise ValueError("body_radius_m must be positive")
    site, east, north, up = _station_basis(lat, lon, radius, angle)
    rho = sat - site
    distance = float(np.linalg.norm(rho))
    if not np.isfinite(distance) or distance < 1e-9:
        raise ValueError("Satellite coincides with the ground station")
    elevation = math.asin(float(np.clip(rho @ up / distance, -1.0, 1.0)))
    azimuth = math.atan2(float(rho @ east), float(rho @ north)) % math.tau
    return dict(
        elevation_rad=elevation,
        elevation_deg=math.degrees(elevation),
        azimuth_rad=azimuth,
        azimuth_deg=math.degrees(azimuth),
        slant_range_m=distance,
    )


def _azimuth_at_crossing(a: float, b: float, fraction: float) -> float:
    delta = ((b - a + math.pi) % math.tau) - math.pi
    return float((a + fraction * delta) % math.tau)


def passes_from_history(
    history: Iterable[Mapping[str, Any]],
    epoch: str,
    body: str,
    station_lat_deg: float,
    station_lon_deg: float,
    elevation_mask_deg: float = 10.0,
) -> Dict[str, Any]:
    """Compute contiguous above-mask access intervals from sampled history."""
    if body not in ("earth", "moon", "mars"):
        raise ValueError("Unsupported ground-station body")
    lat = _num(station_lat_deg, "station_lat_deg")
    lon = _num(station_lon_deg, "station_lon_deg")
    mask = _num(elevation_mask_deg, "elevation_mask_deg")
    if not -90 <= lat <= 90 or not -180 <= lon <= 180:
        raise ValueError("Station latitude/longitude out of range")
    if not 0 <= mask <= 90:
        raise ValueError("elevation_mask_deg must be in [0, 90]")
    rows = list(history)
    if len(rows) < 2:
        raise ValueError("History needs at least two samples")
    b = BODIES_3D[body]
    utc_days = (utc(epoch) - J2000).total_seconds() / 86400.0
    times: list[float] = []
    elevations: list[float] = []
    azimuths: list[float] = []
    ranges: list[float] = []
    for row in rows:
        t = _num(row.get("t"), "sample time")
        if times and t <= times[-1]:
            raise ValueError("History times must increase")
        sat = _unit_vec(row.get("r"), "sample position")
        look = topocentric(
            sat,
            _rotation_angle(body, utc_days, t),
            lat,
            lon,
            b.radius,
        )
        times.append(t)
        elevations.append(look["elevation_deg"])
        azimuths.append(look["azimuth_rad"])
        ranges.append(look["slant_range_m"])
    t_arr = np.asarray(times)
    e_arr = np.asarray(elevations)
    a_arr = np.asarray(azimuths)
    r_arr = np.asarray(ranges)
    above = e_arr >= mask
    passes: list[dict[str, Any]] = []

    def cross(i: int, j: int) -> tuple[float, float, float]:
        denom = e_arr[j] - e_arr[i]
        fraction = 0.5 if abs(denom) < 1e-15 else float((mask - e_arr[i]) / denom)
        fraction = float(np.clip(fraction, 0.0, 1.0))
        t_c = float(t_arr[i] + fraction * (t_arr[j] - t_arr[i]))
        az_c = _azimuth_at_crossing(
            float(a_arr[i]), float(a_arr[j]), fraction
        )
        range_c = float(r_arr[i] + fraction * (r_arr[j] - r_arr[i]))
        return t_c, az_c, range_c

    i = 0
    while i < len(times):
        if not above[i]:
            i += 1
            continue
        start_index = i
        partial_start = i == 0
        if partial_start:
            start_t = float(t_arr[i])
            start_az = float(a_arr[i])
            start_range = float(r_arr[i])
        else:
            start_t, start_az, start_range = cross(i - 1, i)
        # Find the end of this contiguous above-mask block.
        j = i
        while j + 1 < len(times) and above[j + 1]:
            j += 1
        partial_end = j == len(times) - 1
        if partial_end:
            end_t = float(t_arr[j])
            end_az = float(a_arr[j])
            end_range = float(r_arr[j])
        else:
            end_t, end_az, end_range = cross(j, j + 1)
        block = slice(start_index, j + 1)
        block_t = t_arr[block]
        block_e = e_arr[block]
        block_a = a_arr[block]
        block_r = r_arr[block]
        max_index = int(np.argmax(block_e))
        passes.append(
            dict(
                start_s=start_t,
                end_s=end_t,
                duration_s=max(0.0, end_t - start_t),
                max_elevation_deg=float(block_e[max_index]),
                max_elevation_s=float(block_t[max_index]),
                azimuth_start_deg=math.degrees(start_az) % 360.0,
                azimuth_end_deg=math.degrees(end_az) % 360.0,
                azimuth_at_max_deg=math.degrees(float(block_a[max_index])) % 360.0,
                slant_range_start_m=start_range,
                slant_range_end_m=end_range,
                slant_range_at_max_m=float(block_r[max_index]),
                min_slant_range_m=float(np.min(block_r)),
                max_slant_range_m=float(np.max(block_r)),
                partial_start=partial_start,
                partial_end=partial_end,
            )
        )
        i = j + 1
    duration = float(t_arr[-1] - t_arr[0])
    access_duration = sum(p["duration_s"] for p in passes)
    return dict(
        station=dict(
            body=body,
            latitude_deg=lat,
            longitude_deg=lon,
            elevation_mask_deg=mask,
            body_radius_m=b.radius,
        ),
        sample_count=len(times),
        duration_s=duration,
        passes=passes,
        pass_count=len(passes),
        access_duration_s=float(access_duration),
        access_fraction=float(access_duration / duration) if duration > 0 else 0.0,
        notice=NOTICE,
    )


def plan_passes(
    config: Config,
    station_lat_deg: float,
    station_lon_deg: float,
    elevation_mask_deg: float = 10.0,
    sample_step_s: float = 10.0,
    provider=None,
    atmosphere=None,
) -> Dict[str, Any]:
    """Propagate the configured mission and return sampled ground-station passes."""
    step = _num(sample_step_s, "sample_step_s")
    if step < 0.05 or step > config.duration:
        raise ValueError("sample_step_s must be in [0.05, duration] seconds")
    samples = int(math.ceil(config.duration / step)) + 1
    if samples > 20000:
        raise ValueError("Too many samples; increase sample_step_s or reduce duration")
    result = simulate(
        config,
        provider=provider,
        atmosphere=atmosphere,
        history_samples=max(2, min(20000, samples)),
    )
    access = passes_from_history(
        result["history"],
        config.epoch,
        config.body,
        station_lat_deg,
        station_lon_deg,
        elevation_mask_deg,
    )
    access.update(
        sample_step_s=step,
        model=dict(
            central_body=config.body,
            mission=config.mission,
            gravity_degree=config.degree,
            drag=config.drag,
            srp=config.srp,
            third_body=config.third_body,
            ephemeris="operator provider" if provider is not None else "analytic low precision",
            atmosphere="operator provider" if atmosphere is not None else "built-in",
        ),
        simulation_summary=result["summary"],
    )
    return access


def parse_request(data: Mapping[str, Any]) -> Dict[str, Any]:
    """Validate a bounded JSON request for the ground-pass API."""
    if not isinstance(data, Mapping):
        raise ValueError("Request must be an object")
    if set(data) - {"config", "station", "sample_step_s"}:
        raise ValueError("Unexpected request field")
    raw_config = data.get("config")
    if not isinstance(raw_config, Mapping):
        raise ValueError("config must be an object")
    config = Config(**dict(raw_config))
    station = data.get("station")
    if not isinstance(station, Mapping):
        raise ValueError("station must be an object")
    if set(station) - {"lat_deg", "lon_deg", "elevation_mask_deg"}:
        raise ValueError("Unexpected station field")
    lat = _num(station.get("lat_deg"), "lat_deg")
    lon = _num(station.get("lon_deg"), "lon_deg")
    mask = _num(station.get("elevation_mask_deg", 10.0), "elevation_mask_deg")
    step = _num(data.get("sample_step_s", min(10.0, config.duration)), "sample_step_s")
    if not -90 <= lat <= 90:
        raise ValueError("lat_deg must be in [-90, 90]")
    if not -180 <= lon <= 180:
        raise ValueError("lon_deg must be in [-180, 180]")
    if not 0 <= mask <= 90:
        raise ValueError("elevation_mask_deg must be in [0, 90]")
    if not 0.05 <= step <= config.duration:
        raise ValueError("sample_step_s must be in [0.05, duration]")
    return dict(
        config=config,
        station_lat_deg=lat,
        station_lon_deg=lon,
        elevation_mask_deg=mask,
        sample_step_s=step,
    )


def _validate_link_config(link: Mapping[str, Any]) -> Dict[str, float]:
    if not isinstance(link, Mapping):
        raise ValueError("link must be an object")
    required = {
        "eirp_dbw",
        "g_over_t_dbk",
        "frequency_hz",
        "data_rate_bps",
        "required_eb_n0_db",
    }
    allowed = required | {"other_losses_db"}
    if set(link) - allowed:
        raise ValueError("Unexpected link field")
    missing = required - set(link)
    if missing:
        raise ValueError("Missing link field: " + ", ".join(sorted(missing)))
    eirp = _num(link["eirp_dbw"], "eirp_dbw")
    gt = _num(link["g_over_t_dbk"], "g_over_t_dbk")
    frequency = _num(link["frequency_hz"], "frequency_hz")
    rate = _num(link["data_rate_bps"], "data_rate_bps")
    required_eb = _num(link["required_eb_n0_db"], "required_eb_n0_db")
    other = _num(link.get("other_losses_db", 0.0), "other_losses_db")
    if not -100.0 <= eirp <= 150.0:
        raise ValueError("eirp_dbw must be in [-100, 150]")
    if not -100.0 <= gt <= 150.0:
        raise ValueError("g_over_t_dbk must be in [-100, 150]")
    if not 0.0 < frequency <= 1e12:
        raise ValueError("frequency_hz must be in (0, 1e12]")
    if not 0.0 < rate <= 1e12:
        raise ValueError("data_rate_bps must be in (0, 1e12]")
    if not -100.0 <= required_eb <= 100.0:
        raise ValueError("required_eb_n0_db must be in [-100, 100]")
    if not 0.0 <= other <= 100.0:
        raise ValueError("other_losses_db must be in [0, 100]")
    return dict(
        eirp_dbw=eirp,
        g_over_t_dbk=gt,
        frequency_hz=frequency,
        data_rate_bps=rate,
        required_eb_n0_db=required_eb,
        other_losses_db=other,
    )


def _max_closure_range_m(link: Mapping[str, float]) -> float | None:
    """Solve FSPL(d_max) for link_margin_db == 0; None if overflow-large."""
    max_fspl_db = (
        link["eirp_dbw"]
        + link["g_over_t_dbk"]
        - BOLTZMANN_DBW_PER_K_HZ
        - link["other_losses_db"]
        - 10.0 * math.log10(link["data_rate_bps"])
        - link["required_eb_n0_db"]
    )
    exponent = max_fspl_db / 20.0
    if exponent > 200.0:
        return None
    if exponent < -200.0:
        return 0.0
    return float((C / (4.0 * math.pi * link["frequency_hz"])) * (10.0**exponent))


def _link_snapshot(link: Mapping[str, float], distance_m: float) -> Dict[str, Any]:
    out = link_budget(
        eirp_dbw=link["eirp_dbw"],
        g_over_t_dbk=link["g_over_t_dbk"],
        frequency_hz=link["frequency_hz"],
        distance_m=distance_m,
        data_rate_bps=link["data_rate_bps"],
        required_eb_n0_db=link["required_eb_n0_db"],
        other_losses_db=link["other_losses_db"],
    )["result"]
    return dict(slant_range_m=float(distance_m), **out)


def _closed_duration_for_pass(
    t_arr: np.ndarray,
    r_arr: np.ndarray,
    start_s: float,
    end_s: float,
    start_r: float,
    end_r: float,
    max_range_m: float | None,
) -> float:
    """Integrate time within [start_s, end_s] where slant_range_m <= max_range_m."""
    if end_s <= start_s:
        return 0.0
    if max_range_m is None:
        return float(end_s - start_s)
    if max_range_m <= 0.0:
        return 0.0
    inside = (t_arr > start_s) & (t_arr < end_s)
    ts = np.concatenate(([start_s], t_arr[inside], [end_s]))
    rs = np.concatenate(([start_r], r_arr[inside], [end_r]))
    total = 0.0
    for t0, t1, r0, r1 in zip(ts[:-1], ts[1:], rs[:-1], rs[1:]):
        dt = float(t1 - t0)
        if dt <= 0.0:
            continue
        ok0 = r0 <= max_range_m
        ok1 = r1 <= max_range_m
        if ok0 and ok1:
            total += dt
        elif ok0 != ok1:
            denom = float(r1 - r0)
            frac = 0.5 if abs(denom) < 1e-15 else (max_range_m - float(r0)) / denom
            frac = float(np.clip(frac, 0.0, 1.0))
            total += dt * (frac if ok0 else 1.0 - frac)
    return float(total)


def evaluate_pass_link(
    pass_info: Mapping[str, Any],
    link: Mapping[str, Any],
    closed_duration_s: float | None = None,
) -> Dict[str, Any]:
    """Attach free-space link metrics and estimated data volume to one pass."""
    cfg = _validate_link_config(link)
    duration_s = _num(pass_info.get("duration_s"), "duration_s")
    if duration_s < 0.0:
        raise ValueError("duration_s must be nonnegative")
    range_at_max = _num(
        pass_info.get("slant_range_at_max_m", pass_info.get("min_slant_range_m")),
        "slant_range_at_max_m",
    )
    range_start = _num(pass_info.get("slant_range_start_m", range_at_max), "slant_range_start_m")
    range_end = _num(pass_info.get("slant_range_end_m", range_at_max), "slant_range_end_m")
    range_worst = _num(
        pass_info.get("max_slant_range_m", max(range_start, range_end, range_at_max)),
        "max_slant_range_m",
    )
    for label, val in (
        ("slant_range_at_max_m", range_at_max),
        ("slant_range_start_m", range_start),
        ("slant_range_end_m", range_end),
        ("max_slant_range_m", range_worst),
    ):
        if val <= 0.0:
            raise ValueError(f"{label} must be positive")
    at_max = _link_snapshot(cfg, range_at_max)
    at_start = _link_snapshot(cfg, range_start)
    at_end = _link_snapshot(cfg, range_end)
    at_worst = _link_snapshot(cfg, range_worst)
    if closed_duration_s is None:
        # Without sampled range history, only credit the pass if worst range closes.
        closed_s = duration_s if at_worst["closes"] else 0.0
    else:
        closed_s = float(np.clip(_num(closed_duration_s, "closed_duration_s"), 0.0, duration_s))
    data_bits = closed_s * cfg["data_rate_bps"]
    ideal_bits = duration_s * cfg["data_rate_bps"]
    return {
        **dict(pass_info),
        "slant_range_at_max_m": range_at_max,
        "link_at_max_elevation": at_max,
        "link_at_start": at_start,
        "link_at_end": at_end,
        "link_at_worst_range": at_worst,
        "link_closes_at_max_elevation": bool(at_max["closes"]),
        "link_closes_full_pass": bool(at_worst["closes"]),
        "link_closed_duration_s": closed_s,
        "data_volume_bits": float(data_bits),
        "data_volume_mbytes": float(data_bits / 8e6),
        "ideal_pass_data_volume_bits": float(ideal_bits),
    }


def plan_contacts(
    config: Config,
    station_lat_deg: float,
    station_lon_deg: float,
    link: Mapping[str, Any],
    elevation_mask_deg: float = 10.0,
    sample_step_s: float = 10.0,
    provider=None,
    atmosphere=None,
) -> Dict[str, Any]:
    """Plan ground-station passes enriched with free-space link budgets and data volume."""
    link_cfg = _validate_link_config(link)
    step = _num(sample_step_s, "sample_step_s")
    if step < 0.05 or step > config.duration:
        raise ValueError("sample_step_s must be in [0.05, duration] seconds")
    samples = int(math.ceil(config.duration / step)) + 1
    if samples > 20000:
        raise ValueError("Too many samples; increase sample_step_s or reduce duration")
    result = simulate(
        config,
        provider=provider,
        atmosphere=atmosphere,
        history_samples=max(2, min(20000, samples)),
    )
    access = passes_from_history(
        result["history"],
        config.epoch,
        config.body,
        station_lat_deg,
        station_lon_deg,
        elevation_mask_deg,
    )
    b = BODIES_3D[config.body]
    utc_days = (utc(config.epoch) - J2000).total_seconds() / 86400.0
    t_arr = np.array([float(row["t"]) for row in result["history"]], dtype=float)
    r_arr = np.array(
        [
            topocentric(
                row["r"],
                _rotation_angle(config.body, utc_days, float(row["t"])),
                station_lat_deg,
                station_lon_deg,
                b.radius,
            )["slant_range_m"]
            for row in result["history"]
        ],
        dtype=float,
    )
    max_range_m = _max_closure_range_m(link_cfg)
    contacts = []
    for p in access["passes"]:
        closed_s = _closed_duration_for_pass(
            t_arr,
            r_arr,
            p["start_s"],
            p["end_s"],
            p["slant_range_start_m"],
            p["slant_range_end_m"],
            max_range_m,
        )
        contacts.append(evaluate_pass_link(p, link_cfg, closed_duration_s=closed_s))
    total_closed_s = sum(c["link_closed_duration_s"] for c in contacts)
    total_bits = sum(c["data_volume_bits"] for c in contacts)
    total_ideal_bits = sum(c["ideal_pass_data_volume_bits"] for c in contacts)
    access.update(
        passes=contacts,
        link=link_cfg,
        max_closure_slant_range_m=max_range_m,
        closed_pass_count=sum(c["link_closes_at_max_elevation"] for c in contacts),
        full_closure_pass_count=sum(c["link_closes_full_pass"] for c in contacts),
        total_link_closed_duration_s=float(total_closed_s),
        total_data_volume_bits=float(total_bits),
        total_data_volume_mbytes=float(total_bits / 8e6),
        total_ideal_pass_data_volume_bits=float(total_ideal_bits),
        sample_step_s=step,
        assumptions=list(CONTACT_ASSUMPTIONS),
        model=dict(
            central_body=config.body,
            mission=config.mission,
            gravity_degree=config.degree,
            drag=config.drag,
            srp=config.srp,
            third_body=config.third_body,
            ephemeris="operator provider" if provider is not None else "analytic low precision",
            atmosphere="operator provider" if atmosphere is not None else "built-in",
        ),
        simulation_summary=result["summary"],
        notice=CONTACT_NOTICE,
    )
    return access


def parse_contact_request(data: Mapping[str, Any]) -> Dict[str, Any]:
    """Validate a bounded JSON request for the ground-contact API."""
    if not isinstance(data, Mapping):
        raise ValueError("Request must be an object")
    if set(data) - {"config", "station", "link", "sample_step_s"}:
        raise ValueError("Unexpected request field")
    base = parse_request(
        {k: v for k, v in data.items() if k != "link"}
    )
    link_cfg = _validate_link_config(data.get("link"))
    base["link"] = link_cfg
    return base


def _merged_intervals(intervals: list[tuple[float, float]]) -> list[tuple[float, float]]:
    if not intervals:
        return []
    ordered = sorted((float(a), float(b)) for a, b in intervals if b > a)
    if not ordered:
        return []
    merged = [ordered[0]]
    for a, b in ordered[1:]:
        pa, pb = merged[-1]
        if a <= pb:
            merged[-1] = (pa, max(pb, b))
        else:
            merged.append((a, b))
    return merged


def _max_gap_in_window(
    merged: list[tuple[float, float]], window_start: float, window_end: float
) -> float:
    if window_end <= window_start:
        return 0.0
    cursor = window_start
    best = 0.0
    for a, b in merged:
        if a > cursor:
            best = max(best, min(a, window_end) - cursor)
        cursor = max(cursor, b)
        if cursor >= window_end:
            return float(best)
    return float(max(best, window_end - cursor))


def _subtract_intervals(
    start_s: float, end_s: float, blocked: list[tuple[float, float]]
) -> list[tuple[float, float]]:
    pieces = [(start_s, end_s)]
    for b0, b1 in blocked:
        next_pieces = []
        for p0, p1 in pieces:
            if b1 <= p0 or b0 >= p1:
                next_pieces.append((p0, p1))
                continue
            if b0 > p0:
                next_pieces.append((p0, b0))
            if b1 < p1:
                next_pieces.append((b1, p1))
        pieces = next_pieces
        if not pieces:
            break
    return [(a, b) for a, b in pieces if b - a > 1e-6]


def _validate_stations(
    stations: Any, default_link: Dict[str, float] | None
) -> list[Dict[str, Any]]:
    if not isinstance(stations, (list, tuple)) or not 1 <= len(stations) <= 16:
        raise ValueError("stations must contain 1–16 station definitions")
    seen: set[str] = set()
    cleaned: list[Dict[str, Any]] = []
    for raw in stations:
        if not isinstance(raw, Mapping):
            raise ValueError("Each station must be an object")
        allowed = {"id", "lat_deg", "lon_deg", "elevation_mask_deg", "priority", "link"}
        if set(raw) - allowed:
            raise ValueError("Unexpected station field")
        sid = raw.get("id")
        if not isinstance(sid, str) or not STATION_ID_RE.fullmatch(sid):
            raise ValueError("station id must match ^[A-Za-z0-9_-]{1,32}$")
        if sid in seen:
            raise ValueError(f"Duplicate station id: {sid}")
        seen.add(sid)
        lat = _num(raw.get("lat_deg"), "lat_deg")
        lon = _num(raw.get("lon_deg"), "lon_deg")
        mask = _num(raw.get("elevation_mask_deg", 10.0), "elevation_mask_deg")
        if not -90.0 <= lat <= 90.0 or not -180.0 <= lon <= 180.0:
            raise ValueError("Station latitude/longitude out of range")
        if not 0.0 <= mask <= 90.0:
            raise ValueError("elevation_mask_deg must be in [0, 90]")
        priority = raw.get("priority", 0)
        if type(priority) is not int or not 0 <= priority <= 100:
            raise ValueError("priority must be an integer in [0, 100]")
        if "link" in raw and raw["link"] is not None:
            link_cfg = _validate_link_config(raw["link"])
        elif default_link is not None:
            link_cfg = dict(default_link)
        else:
            raise ValueError(f"Station '{sid}' requires a link configuration")
        cleaned.append(
            dict(
                id=sid,
                lat_deg=lat,
                lon_deg=lon,
                elevation_mask_deg=mask,
                priority=priority,
                link=link_cfg,
            )
        )
    return cleaned


def _trim_contact(
    candidate: Mapping[str, Any],
    new_start: float,
    new_end: float,
    t_arr: np.ndarray,
    r_arr: np.ndarray,
    e_arr: np.ndarray,
    link_cfg: Mapping[str, float],
    max_range_m: float | None,
) -> Dict[str, Any]:
    r_start = float(np.interp(new_start, t_arr, r_arr))
    r_end = float(np.interp(new_end, t_arr, r_arr))
    inside = (t_arr > new_start) & (t_arr < new_end)
    ts = np.concatenate(([new_start], t_arr[inside], [new_end]))
    rs = np.concatenate(([r_start], r_arr[inside], [r_end]))
    es = np.concatenate(
        ([float(np.interp(new_start, t_arr, e_arr))], e_arr[inside], [float(np.interp(new_end, t_arr, e_arr))])
    )
    max_idx = int(np.argmax(es))
    closed_s = _closed_duration_for_pass(
        t_arr, r_arr, new_start, new_end, r_start, r_end, max_range_m
    )
    updated_pass = dict(
        station_id=candidate["station_id"],
        priority=candidate["priority"],
        pass_index=candidate["pass_index"],
        start_s=float(new_start),
        end_s=float(new_end),
        duration_s=float(max(0.0, new_end - new_start)),
        max_elevation_deg=float(es[max_idx]),
        max_elevation_s=float(ts[max_idx]),
        slant_range_start_m=r_start,
        slant_range_end_m=r_end,
        slant_range_at_max_m=float(rs[max_idx]),
        min_slant_range_m=float(np.min(rs)),
        max_slant_range_m=float(np.max(rs)),
        trimmed=True,
        original_start_s=float(candidate["start_s"]),
        original_end_s=float(candidate["end_s"]),
    )
    return evaluate_pass_link(updated_pass, link_cfg, closed_duration_s=closed_s)


def plan_network_contacts(
    config: Config,
    stations: Iterable[Mapping[str, Any]],
    link: Mapping[str, Any] | None = None,
    sample_step_s: float = 10.0,
    handover_s: float = 0.0,
    policy: str = "priority",
    overlap_mode: str = "exclusive",
    provider=None,
    atmosphere=None,
) -> Dict[str, Any]:
    """Plan and allocate contacts across multiple ground stations on a single link."""
    default_link = _validate_link_config(link) if link is not None else None
    station_list = _validate_stations(list(stations), default_link)
    step = _num(sample_step_s, "sample_step_s")
    if step < 0.05 or step > config.duration:
        raise ValueError("sample_step_s must be in [0.05, duration] seconds")
    handover = _num(handover_s, "handover_s")
    if not 0.0 <= handover <= 3600.0:
        raise ValueError("handover_s must be in [0, 3600] seconds")
    if policy not in ("priority", "data_volume", "earliest"):
        raise ValueError("policy must be 'priority', 'data_volume' or 'earliest'")
    if overlap_mode not in ("exclusive", "trim"):
        raise ValueError("overlap_mode must be 'exclusive' or 'trim'")
    samples = int(math.ceil(config.duration / step)) + 1
    if samples > 20000:
        raise ValueError("Too many samples; increase sample_step_s or reduce duration")

    result = simulate(
        config,
        provider=provider,
        atmosphere=atmosphere,
        history_samples=max(2, min(20000, samples)),
    )
    history = result["history"]
    b = BODIES_3D[config.body]
    utc_days = (utc(config.epoch) - J2000).total_seconds() / 86400.0
    t_arr = np.array([float(row["t"]) for row in history], dtype=float)
    angles = [_rotation_angle(config.body, utc_days, float(row["t"])) for row in history]
    window_start = float(t_arr[0])
    window_end = float(t_arr[-1])
    window_duration = max(0.0, window_end - window_start)

    per_station: list[Dict[str, Any]] = []
    candidates: list[Dict[str, Any]] = []
    station_series: Dict[str, tuple[np.ndarray, np.ndarray, Dict[str, float], float | None]] = {}
    raw_intervals: list[tuple[float, float]] = []

    for st in station_list:
        looks = [
            topocentric(row["r"], ang, st["lat_deg"], st["lon_deg"], b.radius)
            for row, ang in zip(history, angles)
        ]
        r_arr = np.array([lk["slant_range_m"] for lk in looks], dtype=float)
        e_arr = np.array([lk["elevation_deg"] for lk in looks], dtype=float)
        max_range_m = _max_closure_range_m(st["link"])
        station_series[st["id"]] = (r_arr, e_arr, st["link"], max_range_m)

        access = passes_from_history(
            history,
            config.epoch,
            config.body,
            st["lat_deg"],
            st["lon_deg"],
            st["elevation_mask_deg"],
        )
        contacts = []
        for idx, p in enumerate(access["passes"]):
            raw_intervals.append((p["start_s"], p["end_s"]))
            closed_s = _closed_duration_for_pass(
                t_arr,
                r_arr,
                p["start_s"],
                p["end_s"],
                p["slant_range_start_m"],
                p["slant_range_end_m"],
                max_range_m,
            )
            enriched = evaluate_pass_link(p, st["link"], closed_duration_s=closed_s)
            enriched.update(
                station_id=st["id"],
                priority=st["priority"],
                pass_index=idx,
                trimmed=False,
            )
            contacts.append(enriched)
            candidates.append(enriched)
        raw_closed_s = sum(c["link_closed_duration_s"] for c in contacts)
        raw_bits = sum(c["data_volume_bits"] for c in contacts)
        per_station.append(
            dict(
                station=dict(
                    id=st["id"],
                    lat_deg=st["lat_deg"],
                    lon_deg=st["lon_deg"],
                    elevation_mask_deg=st["elevation_mask_deg"],
                    priority=st["priority"],
                    body=config.body,
                ),
                link=dict(st["link"]),
                max_closure_slant_range_m=max_range_m,
                pass_count=len(contacts),
                closed_pass_count=sum(c["link_closes_at_max_elevation"] for c in contacts),
                access_duration_s=float(access["access_duration_s"]),
                access_fraction=float(access["access_fraction"]),
                total_link_closed_duration_s=float(raw_closed_s),
                total_data_volume_bits=float(raw_bits),
                total_data_volume_mbytes=float(raw_bits / 8e6),
                passes=contacts,
            )
        )

    # Detect all raw overlapping pass pairs across distinct stations.
    ordered_raw = sorted(candidates, key=lambda c: (c["start_s"], c["end_s"], c["station_id"]))
    overlap_count = 0
    total_overlap_s = 0.0
    overlap_pairs: list[Dict[str, Any]] = []
    for i, first in enumerate(ordered_raw):
        for second in ordered_raw[i + 1 :]:
            if second["start_s"] >= first["end_s"]:
                break
            if second["station_id"] == first["station_id"]:
                continue
            ov_start = max(first["start_s"], second["start_s"])
            ov_end = min(first["end_s"], second["end_s"])
            ov_dur = ov_end - ov_start
            if ov_dur > 1e-9:
                overlap_count += 1
                total_overlap_s += ov_dur
                if len(overlap_pairs) < 200:
                    overlap_pairs.append(
                        dict(
                            station_a=first["station_id"],
                            station_b=second["station_id"],
                            start_s=float(ov_start),
                            end_s=float(ov_end),
                            duration_s=float(ov_dur),
                        )
                    )

    # Deterministic greedy contact allocation under single-antenna + handover gap.
    def rank_key(item: Mapping[str, Any]) -> tuple[Any, ...]:
        if policy == "data_volume":
            return (-item["data_volume_bits"], -item["priority"], item["start_s"], item["station_id"])
        if policy == "earliest":
            return (item["start_s"], -item["priority"], -item["data_volume_bits"], item["station_id"])
        return (-item["priority"], -item["data_volume_bits"], item["start_s"], item["station_id"])

    allocated: list[Dict[str, Any]] = []
    conflicts: list[Dict[str, Any]] = []
    trimmed_count = 0
    for cand in sorted(candidates, key=rank_key):
        blocked_by = [
            a["station_id"]
            for a in allocated
            if cand["start_s"] < a["end_s"] + handover - 1e-9
            and cand["end_s"] > a["start_s"] - handover + 1e-9
        ]
        if not blocked_by:
            allocated.append(dict(cand))
            continue
        if overlap_mode == "trim":
            blocked_ranges = [
                (a["start_s"] - handover, a["end_s"] + handover) for a in allocated
            ]
            pieces = _subtract_intervals(cand["start_s"], cand["end_s"], blocked_ranges)
            if pieces:
                best_start, best_end = max(pieces, key=lambda pair: pair[1] - pair[0])
                r_arr, e_arr, lcfg, max_r = station_series[cand["station_id"]]
                trimmed = _trim_contact(
                    cand, best_start, best_end, t_arr, r_arr, e_arr, lcfg, max_r
                )
                allocated.append(trimmed)
                trimmed_count += 1
                conflicts.append(
                    dict(
                        station_id=cand["station_id"],
                        pass_index=cand["pass_index"],
                        start_s=float(cand["start_s"]),
                        end_s=float(cand["end_s"]),
                        blocked_by=sorted(set(blocked_by)),
                        resolution="trimmed",
                        allocated_start_s=float(best_start),
                        allocated_end_s=float(best_end),
                    )
                )
                continue
        conflicts.append(
            dict(
                station_id=cand["station_id"],
                pass_index=cand["pass_index"],
                start_s=float(cand["start_s"]),
                end_s=float(cand["end_s"]),
                blocked_by=sorted(set(blocked_by)),
                resolution="dropped",
            )
        )

    schedule = sorted(allocated, key=lambda c: (c["start_s"], c["end_s"], c["station_id"]))
    handover_events: list[Dict[str, Any]] = []
    gaps: list[float] = []
    for prev, nxt in zip(schedule, schedule[1:]):
        gap = max(0.0, float(nxt["start_s"] - prev["end_s"]))
        gaps.append(gap)
        if nxt["station_id"] != prev["station_id"] and len(handover_events) < 200:
            handover_events.append(
                dict(
                    from_station=prev["station_id"],
                    to_station=nxt["station_id"],
                    end_s=float(prev["end_s"]),
                    next_start_s=float(nxt["start_s"]),
                    gap_s=gap,
                )
            )
    handover_count = sum(
        1 for prev, nxt in zip(schedule, schedule[1:]) if nxt["station_id"] != prev["station_id"]
    )

    raw_union = _merged_intervals(raw_intervals)
    raw_union_s = sum(b_ - a_ for a_, b_ in raw_union)
    sched_intervals = _merged_intervals([(c["start_s"], c["end_s"]) for c in schedule])
    sched_duration_s = sum(c["duration_s"] for c in schedule)
    sched_closed_s = sum(c["link_closed_duration_s"] for c in schedule)
    sched_bits = sum(c["data_volume_bits"] for c in schedule)
    raw_total_bits = sum(c["data_volume_bits"] for c in candidates)
    dropped_count = sum(1 for cf in conflicts if cf["resolution"] == "dropped")

    # Populate per-station scheduled totals.
    for entry in per_station:
        sid = entry["station"]["id"]
        mine = [c for c in schedule if c["station_id"] == sid]
        entry["scheduled_contact_count"] = len(mine)
        entry["scheduled_duration_s"] = float(sum(c["duration_s"] for c in mine))
        entry["scheduled_data_volume_bits"] = float(sum(c["data_volume_bits"] for c in mine))
        entry["scheduled_data_volume_mbytes"] = float(entry["scheduled_data_volume_bits"] / 8e6)

    return dict(
        policy=policy,
        overlap_mode=overlap_mode,
        handover_s=handover,
        duration_s=window_duration,
        sample_count=len(history),
        sample_step_s=step,
        station_count=len(station_list),
        stations=per_station,
        schedule=schedule,
        conflicts=conflicts,
        metrics=dict(
            raw_pass_count=len(candidates),
            raw_total_data_volume_bits=float(raw_total_bits),
            raw_total_data_volume_mbytes=float(raw_total_bits / 8e6),
            coverage_union_duration_s=float(raw_union_s),
            coverage_union_fraction=float(raw_union_s / window_duration) if window_duration > 0 else 0.0,
            coverage_gap_max_s=_max_gap_in_window(raw_union, window_start, window_end),
            overlap_count=overlap_count,
            total_overlap_duration_s=float(total_overlap_s),
            overlap_pairs=overlap_pairs,
            scheduled_contact_count=len(schedule),
            dropped_conflict_count=dropped_count,
            trimmed_contact_count=trimmed_count,
            scheduled_duration_s=float(sched_duration_s),
            scheduled_coverage_fraction=(
                float(sum(b_ - a_ for a_, b_ in sched_intervals) / window_duration)
                if window_duration > 0
                else 0.0
            ),
            scheduled_gap_max_s=_max_gap_in_window(sched_intervals, window_start, window_end),
            scheduled_link_closed_duration_s=float(sched_closed_s),
            scheduled_data_volume_bits=float(sched_bits),
            scheduled_data_volume_mbytes=float(sched_bits / 8e6),
            allocation_ratio_vs_unconstrained=(
                float(sched_bits / raw_total_bits) if raw_total_bits > 0 else 0.0
            ),
            handover_count=handover_count,
            min_handover_gap_s=min(gaps) if gaps else None,
            mean_handover_gap_s=(sum(gaps) / len(gaps)) if gaps else None,
            handovers=handover_events,
        ),
        model=dict(
            central_body=config.body,
            mission=config.mission,
            gravity_degree=config.degree,
            drag=config.drag,
            srp=config.srp,
            third_body=config.third_body,
            ephemeris="operator provider" if provider is not None else "analytic low precision",
            atmosphere="operator provider" if atmosphere is not None else "built-in",
        ),
        simulation_summary=result["summary"],
        assumptions=list(NETWORK_ASSUMPTIONS),
        notice=NETWORK_NOTICE,
    )


def parse_network_request(data: Mapping[str, Any]) -> Dict[str, Any]:
    """Validate a bounded JSON request for the multi-station contact API."""
    if not isinstance(data, Mapping):
        raise ValueError("Request must be an object")
    allowed = {
        "config",
        "stations",
        "link",
        "sample_step_s",
        "handover_s",
        "policy",
        "overlap_mode",
    }
    if set(data) - allowed:
        raise ValueError("Unexpected request field")
    raw_config = data.get("config")
    if not isinstance(raw_config, Mapping):
        raise ValueError("config must be an object")
    config = Config(**dict(raw_config))
    default_link = (
        _validate_link_config(data["link"])
        if "link" in data and data["link"] is not None
        else None
    )
    stations = _validate_stations(data.get("stations"), default_link)
    step = _num(data.get("sample_step_s", min(10.0, config.duration)), "sample_step_s")
    handover = _num(data.get("handover_s", 0.0), "handover_s")
    policy = data.get("policy", "priority")
    overlap_mode = data.get("overlap_mode", "exclusive")
    if not 0.05 <= step <= config.duration:
        raise ValueError("sample_step_s must be in [0.05, duration]")
    if not 0.0 <= handover <= 3600.0:
        raise ValueError("handover_s must be in [0, 3600]")
    if policy not in ("priority", "data_volume", "earliest"):
        raise ValueError("policy must be 'priority', 'data_volume' or 'earliest'")
    if overlap_mode not in ("exclusive", "trim"):
        raise ValueError("overlap_mode must be 'exclusive' or 'trim'")
    return dict(
        config=config,
        stations=stations,
        link=default_link,
        sample_step_s=step,
        handover_s=handover,
        policy=policy,
        overlap_mode=overlap_mode,
    )
