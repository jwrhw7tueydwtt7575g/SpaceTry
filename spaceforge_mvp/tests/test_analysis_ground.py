import math

import pytest
from fastapi.testclient import TestClient

from spaceforge_mvp.analysis.config import Config
from spaceforge_mvp.analysis.constants import BODIES_3D
from spaceforge_mvp.analysis.frames import J2000, gmst, utc
from spaceforge_mvp.analysis.ground import (
    evaluate_pass_link,
    parse_contact_request,
    parse_network_request,
    parse_request,
    passes_from_history,
    plan_contacts,
    plan_network_contacts,
    plan_passes,
    topocentric,
)
from spaceforge_mvp.mission.sessions import SessionManager
from spaceforge_mvp.web.server import create_app

b = BODIES_3D["earth"]
R = b.radius


def test_topocentric_cardinal_directions():
    site = [R, 0.0, 0.0]
    over = topocentric([R + 1000.0, 0.0, 0.0], 0.0, 0.0, 0.0, R)
    assert over["elevation_deg"] == pytest.approx(90.0)
    assert over["slant_range_m"] == pytest.approx(1000.0)
    east = topocentric([R, 1000.0, 0.0], 0.0, 0.0, 0.0, R)
    assert east["elevation_deg"] == pytest.approx(0.0, abs=1e-12)
    assert east["azimuth_deg"] == pytest.approx(90.0)
    north = topocentric([R, 0.0, 1000.0], 0.0, 0.0, 0.0, R)
    assert north["azimuth_deg"] == pytest.approx(0.0)
    diagonal = topocentric([R + 1000.0, 0.0, 1000.0], 0.0, 0.0, 0.0, R)
    assert diagonal["elevation_deg"] == pytest.approx(45.0)
    assert diagonal["azimuth_deg"] == pytest.approx(0.0)
    with pytest.raises(ValueError):
        topocentric(site, 0.0, 0.0, 0.0, R)
    with pytest.raises(ValueError):
        topocentric([R + 1000, 0, 0], 0.0, 91.0, 0.0, R)


def _station_longitude_under_initial_state(config):
    days = (utc(config.epoch) - J2000).total_seconds() / 86400.0
    lon = -math.degrees(gmst(days))
    return ((lon + 180.0) % 360.0) - 180.0


def test_pass_planning_and_mask():
    config = Config(
        mission="orbit",
        duration=120.0,
        altitude_km=400.0,
        degree=0,
        step=5.0,
        tolerance=1e-9,
        epoch="2025-01-01T00:00:00Z",
    )
    lon = _station_longitude_under_initial_state(config)
    result = plan_passes(config, 0.0, lon, 10.0, 2.0)
    assert result["pass_count"] == 1
    assert result["model"]["gravity_degree"] == 0
    assert result["sample_step_s"] == 2.0
    assert result["station"]["latitude_deg"] == 0.0
    assert result["notice"].startswith("Ground-station access aid")
    pass_info = result["passes"][0]
    assert pass_info["partial_start"] and pass_info["partial_end"]
    assert pass_info["max_elevation_deg"] == pytest.approx(90.0, abs=0.05)
    assert pass_info["min_slant_range_m"] == pytest.approx(400000.0, abs=5.0)
    assert pass_info["azimuth_start_deg"] == pytest.approx(0.0, abs=1e-6)
    assert pass_info["duration_s"] == pytest.approx(120.0)
    assert result["access_fraction"] == pytest.approx(1.0)

    # A station on the opposite side of Earth cannot see the satellite in this
    # short window near the initial ascending point.
    opposite = ((lon + 180.0 + 180.0) % 360.0) - 180.0
    hidden = plan_passes(config, 0.0, opposite, 10.0, 2.0)
    assert hidden["pass_count"] == 0
    assert hidden["access_fraction"] == 0.0


def test_passes_from_history_crossings():
    config = Config(
        mission="orbit",
        duration=600.0,
        altitude_km=400.0,
        degree=0,
        step=10.0,
        tolerance=1e-9,
    )
    lon = _station_longitude_under_initial_state(config)
    # Build a coarse synthetic arc that dips below and returns above the mask.
    from spaceforge_mvp.analysis.missions import simulate

    rows = simulate(config, history_samples=60)["history"]
    summary = passes_from_history(rows, config.epoch, "earth", 0.0, lon, 10.0)
    assert summary["pass_count"] >= 1
    for row in summary["passes"]:
        assert row["duration_s"] >= 0
        assert row["start_s"] <= row["end_s"]
        assert -1e-6 <= row["azimuth_start_deg"] <= 360.0
        assert 0 <= row["max_elevation_deg"] <= 90.0 + 1e-9
    with pytest.raises(ValueError):
        passes_from_history([], config.epoch, "earth", 0.0, 0.0)
    with pytest.raises(ValueError):
        passes_from_history(rows, config.epoch, "earth", 0.0, lon, 91.0)
    with pytest.raises(ValueError):
        plan_passes(config, 0.0, lon, 10.0, 0.001)


def test_ground_request_validation_and_api(tmp_path, monkeypatch):
    config = Config(
        mission="orbit",
        duration=20.0,
        altitude_km=400.0,
        degree=0,
        step=5.0,
        tolerance=1e-9,
    )
    lon = _station_longitude_under_initial_state(config)
    request = parse_request(
        dict(
            config=config.__dict__,
            station=dict(lat_deg=0.0, lon_deg=lon, elevation_mask_deg=10.0),
            sample_step_s=2.0,
        )
    )
    assert request["config"].duration == 20.0
    for bad in [
        {},
        {"config": {}, "station": {"lat_deg": 0, "lon_deg": 0, "extra": 1}},
        {"config": {}, "station": {"lat_deg": 95, "lon_deg": 0}},
        {"config": {}, "station": {"lat_deg": 0, "lon_deg": 0}, "extra": 1},
        {"config": {"duration": -1}, "station": {"lat_deg": 0, "lon_deg": 0}},
    ]:
        with pytest.raises(ValueError):
            parse_request(bad)
    monkeypatch.setenv("ANALYSIS_DIR", str(tmp_path / "analysis"))
    api = TestClient(
        create_app(SessionManager(tmp_path / "sessions")),
        base_url="http://testserver/api/analysis/",
    )
    assert api.get("ground").json()["route"] == "/api/analysis/ground/passes"
    body = dict(
        config=config.__dict__,
        station=dict(lat_deg=0.0, lon_deg=lon, elevation_mask_deg=10.0),
        sample_step_s=2.0,
    )
    response = api.post("ground/passes", json=body)
    assert response.status_code == 200, response.text
    assert response.json()["pass_count"] == 1
    assert api.post("ground/passes", json={**body, "extra": 1}).status_code == 422
    bad_body = dict(body, station={"lat_deg": 95, "lon_deg": 0})
    assert api.post("ground/passes", json=bad_body).status_code == 422


def test_contact_planning_link_closure_data_volume_and_api(tmp_path, monkeypatch):
    from spaceforge_mvp.analysis.design import link_budget

    config = Config(
        mission="orbit",
        duration=120.0,
        altitude_km=400.0,
        degree=0,
        step=5.0,
        tolerance=1e-9,
        epoch="2025-01-01T00:00:00Z",
    )
    lon = _station_longitude_under_initial_state(config)
    strong_link = dict(
        eirp_dbw=25.0,
        g_over_t_dbk=12.0,
        frequency_hz=8.2e9,
        data_rate_bps=1e6,
        required_eb_n0_db=8.0,
        other_losses_db=2.0,
    )
    contacts = plan_contacts(config, 0.0, lon, strong_link, 10.0, 2.0)
    assert contacts["notice"].startswith("Decision support only.")
    assert contacts["pass_count"] == 1
    assert contacts["closed_pass_count"] == 1
    assert contacts["full_closure_pass_count"] == 1
    assert contacts["assumptions"]
    c = contacts["passes"][0]
    expected_max = link_budget(
        eirp_dbw=25.0,
        g_over_t_dbk=12.0,
        frequency_hz=8.2e9,
        distance_m=c["slant_range_at_max_m"],
        data_rate_bps=1e6,
        required_eb_n0_db=8.0,
        other_losses_db=2.0,
    )["result"]
    assert c["link_at_max_elevation"]["received_cn0_db_hz"] == pytest.approx(
        expected_max["received_cn0_db_hz"]
    )
    assert c["link_at_max_elevation"]["eb_n0_db"] == pytest.approx(
        expected_max["eb_n0_db"]
    )
    assert c["link_at_max_elevation"]["link_margin_db"] == pytest.approx(
        expected_max["link_margin_db"]
    )
    assert c["link_closed_duration_s"] == pytest.approx(c["duration_s"])
    assert c["data_volume_bits"] == pytest.approx(c["duration_s"] * 1e6)
    assert c["data_volume_mbytes"] == pytest.approx(c["data_volume_bits"] / 8e6)
    assert contacts["total_data_volume_bits"] == pytest.approx(c["data_volume_bits"])

    # Tune EIRP so the link closes at zenith (400 km) but drops before worst range.
    mid_range = 0.5 * (c["slant_range_at_max_m"] + c["max_slant_range_m"])
    mid_ref = link_budget(
        eirp_dbw=0.0,
        g_over_t_dbk=12.0,
        frequency_hz=8.2e9,
        distance_m=mid_range,
        data_rate_bps=1e6,
        required_eb_n0_db=8.0,
        other_losses_db=2.0,
    )["result"]
    partial_link = dict(strong_link, eirp_dbw=-mid_ref["link_margin_db"])
    partial = plan_contacts(config, 0.0, lon, partial_link, 10.0, 2.0)
    pc = partial["passes"][0]
    assert partial["max_closure_slant_range_m"] == pytest.approx(mid_range, rel=1e-6)
    assert pc["link_closes_at_max_elevation"] is True
    assert pc["link_closes_full_pass"] is False
    assert 0.0 < pc["link_closed_duration_s"] < pc["duration_s"]
    assert pc["data_volume_bits"] == pytest.approx(pc["link_closed_duration_s"] * 1e6)
    assert pc["data_volume_bits"] < pc["ideal_pass_data_volume_bits"]

    # Weak link never closes even at max elevation.
    weak_link = dict(strong_link, eirp_dbw=-50.0)
    weak = plan_contacts(config, 0.0, lon, weak_link, 10.0, 2.0)
    assert weak["pass_count"] == 1
    assert weak["closed_pass_count"] == 0
    assert weak["total_data_volume_bits"] == 0.0

    # No-pass geometry returns zero contacts and zero data volume.
    opposite = ((lon + 180.0 + 180.0) % 360.0) - 180.0
    empty = plan_contacts(config, 0.0, opposite, strong_link, 10.0, 2.0)
    assert empty["pass_count"] == 0
    assert empty["closed_pass_count"] == 0
    assert empty["total_data_volume_bits"] == 0.0

    # evaluate_pass_link conservative default without sampled history.
    ev = evaluate_pass_link(
        dict(
            duration_s=100.0,
            slant_range_at_max_m=c["slant_range_at_max_m"],
            max_slant_range_m=c["max_slant_range_m"],
        ),
        partial_link,
    )
    assert ev["link_closes_at_max_elevation"] is True
    assert ev["link_closes_full_pass"] is False
    assert ev["link_closed_duration_s"] == 0.0

    # Validation edge cases: NaN/Inf, bool, negative loss, missing/extra fields.
    base_req = dict(
        config=config.__dict__,
        station=dict(lat_deg=0.0, lon_deg=lon, elevation_mask_deg=10.0),
        link=strong_link,
        sample_step_s=2.0,
    )
    assert parse_contact_request(base_req)["link"]["data_rate_bps"] == 1e6
    for bad_link in [
        None,
        {},
        {**strong_link, "extra": 1},
        {**strong_link, "frequency_hz": 0},
        {**strong_link, "data_rate_bps": float("nan")},
        {**strong_link, "eirp_dbw": True},
        {**strong_link, "other_losses_db": -1.0},
        {**strong_link, "required_eb_n0_db": float("inf")},
    ]:
        with pytest.raises(ValueError):
            parse_contact_request({**base_req, "link": bad_link})
    with pytest.raises(ValueError):
        parse_contact_request({**base_req, "extra": 1})

    monkeypatch.setenv("ANALYSIS_DIR", str(tmp_path / "analysis"))
    api = TestClient(
        create_app(SessionManager(tmp_path / "sessions")),
        base_url="http://testserver/api/analysis/",
    )
    assert api.get("ground").json()["contacts_route"] == "/api/analysis/ground/contacts"
    res = api.post("ground/contacts", json=base_req)
    assert res.status_code == 200, res.text
    assert res.json()["closed_pass_count"] == 1
    assert api.post("ground/contacts", json={**base_req, "link": weak_link}).status_code == 200
    assert api.post("ground/contacts", json={**base_req, "link": {**strong_link, "other_losses_db": -2}}).status_code == 422
    assert api.post("ground/contacts", json={k: v for k, v in base_req.items() if k != "link"}).status_code == 422


def test_multi_station_contact_planning_scheduling_and_api(tmp_path, monkeypatch):
    config = Config(
        mission="orbit",
        duration=120.0,
        altitude_km=400.0,
        degree=0,
        step=5.0,
        tolerance=1e-9,
        epoch="2025-01-01T00:00:00Z",
    )
    lon = _station_longitude_under_initial_state(config)
    near_east = ((lon + 4.0 + 180.0) % 360.0) - 180.0
    opposite = ((lon + 180.0 + 180.0) % 360.0) - 180.0
    shared_link = dict(
        eirp_dbw=25.0,
        g_over_t_dbk=12.0,
        frequency_hz=8.2e9,
        data_rate_bps=1e6,
        required_eb_n0_db=8.0,
        other_losses_db=2.0,
    )
    stations = [
        dict(id="STN_A", lat_deg=0.0, lon_deg=lon, elevation_mask_deg=10.0, priority=10),
        dict(id="STN_B", lat_deg=0.0, lon_deg=near_east, elevation_mask_deg=10.0, priority=20),
        dict(
            id="STN_OPP",
            lat_deg=0.0,
            lon_deg=opposite,
            elevation_mask_deg=10.0,
            priority=50,
            link={**shared_link, "data_rate_bps": 2e6},
        ),
    ]
    # Exclusive priority policy allocates STN_B (priority 20) and drops STN_A (overlap).
    net = plan_network_contacts(
        config,
        stations,
        link=shared_link,
        sample_step_s=2.0,
        handover_s=10.0,
        policy="priority",
        overlap_mode="exclusive",
    )
    assert net["notice"].startswith("Decision support only.")
    assert net["station_count"] == 3
    m = net["metrics"]
    assert m["overlap_count"] >= 1
    assert m["total_overlap_duration_s"] > 0.0
    assert m["scheduled_contact_count"] == 1
    assert net["schedule"][0]["station_id"] == "STN_B"
    assert m["dropped_conflict_count"] == 1
    assert m["coverage_union_fraction"] == pytest.approx(1.0)
    assert m["allocation_ratio_vs_unconstrained"] <= 1.0 + 1e-12
    assert m["handover_count"] == 0
    assert m["min_handover_gap_s"] is None

    # Trim mode with a high-priority offset station that sees only the middle of the pass
    # (use a high mask on STN_B so STN_A gets trimmed around STN_B + handover_s).
    trim_stations = [
        dict(id="WIDE", lat_deg=0.0, lon_deg=lon, elevation_mask_deg=10.0, priority=5),
        dict(id="PEAK", lat_deg=0.0, lon_deg=near_east, elevation_mask_deg=45.0, priority=50),
    ]
    trimmed = plan_network_contacts(
        config,
        trim_stations,
        link=shared_link,
        sample_step_s=2.0,
        handover_s=5.0,
        policy="priority",
        overlap_mode="trim",
    )
    tm = trimmed["metrics"]
    assert tm["scheduled_contact_count"] >= 2
    assert tm["trimmed_contact_count"] == 1
    assert tm["handover_count"] >= 1
    assert tm["min_handover_gap_s"] >= 5.0 - 1e-6
    # Verify scheduled intervals never overlap and respect handover_s.
    sched = trimmed["schedule"]
    for prev, nxt in zip(sched, sched[1:]):
        assert nxt["start_s"] - prev["end_s"] >= 5.0 - 1e-6

    # Validation edge cases (duplicate IDs, bool priority, bad policy/mode, missing link, >16 stations).
    base_req = dict(config=config.__dict__, stations=stations, link=shared_link, sample_step_s=2.0)
    assert parse_network_request(base_req)["policy"] == "priority"
    for bad in [
        {**base_req, "stations": []},
        {**base_req, "stations": [stations[0], stations[0]]},
        {**base_req, "stations": [{**stations[0], "id": "bad id!"}]},
        {**base_req, "stations": [{**stations[0], "priority": True}]},
        {**base_req, "stations": [stations[0]], "link": None},
        {**base_req, "stations": [{**stations[0], "id": f"S{i}"} for i in range(17)]},
        {**base_req, "handover_s": -1.0},
        {**base_req, "policy": "optimal_milp"},
        {**base_req, "overlap_mode": "preempt"},
        {**base_req, "extra": 1},
    ]:
        with pytest.raises(ValueError):
            parse_network_request(bad)

    monkeypatch.setenv("ANALYSIS_DIR", str(tmp_path / "analysis"))
    api = TestClient(
        create_app(SessionManager(tmp_path / "sessions")),
        base_url="http://testserver/api/analysis/",
    )
    assert api.get("ground").json()["network_route"] == "/api/analysis/ground/network"
    res = api.post("ground/network", json=base_req)
    assert res.status_code == 200, res.text
    assert res.json()["metrics"]["scheduled_contact_count"] == 1
    assert api.post("ground/network", json={**base_req, "policy": "bad"}).status_code == 422
