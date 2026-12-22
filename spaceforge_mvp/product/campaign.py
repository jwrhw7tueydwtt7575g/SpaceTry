"""Calendar challenges and replay-verified, idempotent awards."""

from datetime import datetime, timezone, timedelta, date
from functools import lru_cache
from fastapi import HTTPException
from sqlalchemy import select
from spaceforge_mvp.mission.params import (
    MissionSpec,
    validate_spec,
    DesignMods,
    HazardsConfig,
)
from spaceforge_mvp.mission.provenance import digest, flight_hash, MODEL
from spaceforge_mvp.mission.scene import build_scene, PAD_RADIUS_M
from spaceforge_mvp.mission.policies import FlightPolicy, run_policy_episode
from spaceforge_mvp.mission.sessions import _read
from . import db as d


def today():
    return datetime.now(timezone.utc).date()


@lru_cache(maxsize=4)
def catalog(day):
    week = day - timedelta(days=day.weekday())
    missions = [
        ("first-orbit", "First Orbit", "Tutorial", "orbit", "orbit", "alba"),
        ("lunar", "Lunar Landing", "Campaign", "landing", "moon", "cairn"),
        ("storm", "Storm Rider", "Campaign", "orbit", "orbit", "vesper"),
        ("dock", "Dock Master", "Campaign", "docking", "station", "farwake"),
        (
            "daily-" + day.isoformat(),
            "Daily approach",
            "Daily",
            "docking",
            "station",
            "rush",
        ),
        (
            "weekly-" + week.isoformat(),
            "Mars arrival",
            "Weekly",
            "orbit_insertion",
            "mars",
            "tundra",
        ),
    ]
    result = {}
    for key, name, group, goal, target, avatar in missions:
        seed = int(digest(key)[:8], 16)
        spec = MissionSpec(
            avatar=avatar,
            prompt=name,
            target=target,
            goal_type=goal,
            episodes=24,
            seed=seed,
        )
        if key == "storm":
            spec.hazards.solar_storm = True
            spec.hazards.solar_storm_timing = "early"
        if group in ("Daily", "Weekly"):
            spec.payload_kg = float(100 + seed % 850)
            spec.hazards = HazardsConfig(sensor_failure=bool(seed % 2))
        if goal == "landing":
            spec.landing_precision_m = float(PAD_RADIUS_M[target])
        else:
            spec.target_altitude_km = spec.resolved_altitude_km()
        scene = build_scene(validate_spec(spec))
        f = scene.analysis["feasibility"]
        result[key] = dict(
            id=key,
            name=name,
            group=group,
            spec=spec.to_dict(),
            difficulty=f["difficulty_score"],
            outcome=f["outcome"],
            flight_hash=flight_hash(spec),
        )
    return result


def logbook(c, owner):
    info = d.get(c, d.progress, owner) or dict(xp=0, streak=0, last_day="")
    xp = info["xp"]
    ranks = ["Cadet", "Navigator", "Pilot", "Commander"]
    last = info["last_day"]
    streak = (
        info["streak"]
        if last and today() - date.fromisoformat(last) <= timedelta(days=1)
        else 0
    )
    return dict(
        xp=xp,
        level=xp // 100 + 1,
        rank=ranks[min(3, xp // 100)],
        streak=streak,
        badges=[x["badge"] for x in d.rows(c, d.badges, d.badges.c.owner == owner)],
        livery={"primary": "#21244e", "accent": "#e9bc57", "secondary": "#fff4c8"}
        if xp >= 50
        else None,
    )


def verify(session):
    if session.status != "complete" or not session.model_id:
        raise HTTPException(409, "Finish training before claiming a flight.")
    model = _read(session.session_dir() / "model.json")
    policy = FlightPolicy.from_model(session.scene, model)
    if (
        model.get("model_version") != MODEL
        or model.get("spec_hash") != digest(session.spec.to_dict())
        or digest(policy.to_model()) != session.report.get("model_hash")
    ):
        raise HTTPException(
            409,
            "This run needs a fresh training flight with the current physics version.",
        )
    result = run_policy_episode(session.scene, policy, seed=1, record_frames=False)
    if (result["reward"], result["success"]) != (
        session.best["reward"],
        session.best["success"],
    ):
        raise HTTPException(409, "Replay verification failed.")
    return result


def claim(db, owner, session):
    key = session.id
    with db.tx() as c:
        existing = d.get(c, d.claims, key)
        if existing:
            if existing["owner"] != owner:
                raise HTTPException(404)
            return dict(
                earned=0,
                awarded=existing["xp"],
                unlocked=[],
                progress=logbook(c, owner),
            )
    result = verify(session)
    day = today()
    campaign = catalog(day)
    goal = session.spec.goal_type
    success = result["success"]
    f = session.scene.analysis["feasibility"]
    final = result["final"]
    hazards = {e.get("type") for e in result["events"]} & {
        "solar_storm",
        "engine_failure",
        "sensor_failure",
        "fuel_leak",
        "wind",
        "debris",
    }
    with db.tx() as c:
        run = d.get(c, d.runs, key)
        if (
            not run
            or run["owner"] != owner
            or run["spec_hash"] != digest(session.spec.to_dict())
        ):
            raise HTTPException(409, "Only server-created flights are eligible.")
        existing = d.get(c, d.claims, key)
        if existing:
            return dict(
                earned=0,
                awarded=existing["xp"],
                unlocked=[],
                progress=logbook(c, owner),
            )
        prior = logbook(c, owner)
        record = d.get(c, d.progress, owner)
        previous = d.rows(
            c,
            d.claims,
            d.claims.c.owner == owner,
            d.claims.c.day == day.isoformat(),
            d.claims.c.goal == goal,
            limit=2,
        )
        bonus = round(
            f["difficulty_score"] * 0.2
            + 10 * final["fuel"]
            + 10 * final["health"]
            + min(10, len(hazards) * 5)
        )
        xp = 0 if len(previous) >= 2 else (40 + bonus if success else 5)
        streak = prior["streak"] + int(
            not record or record["last_day"] != day.isoformat()
        )
        values = dict(xp=prior["xp"] + xp, streak=streak, last_day=day.isoformat())
        if record:
            d.change(c, d.progress, owner, **values)
        else:
            d.put(c, d.progress, owner, **values)
        d.put(
            c,
            d.claims,
            key,
            owner=owner,
            day=day.isoformat(),
            goal=goal,
            xp=xp,
            stats=dict(
                reward=result["reward"],
                success=success,
                fuel=final["fuel"],
                health=final["health"],
                difficulty=f["difficulty_score"],
                hazards=len(hazards),
            ),
        )
        eligible = campaign.get(run["challenge"])
        if (
            owner != "local"
            and eligible
            and eligible["flight_hash"] == flight_hash(session.spec)
            and session.spec.mods == DesignMods()
            and success
        ):
            d.put(
                c,
                d.scores,
                key,
                owner=owner,
                challenge=run["challenge"],
                score=round(1000 * result["reward"]),
                policy_hash=session.report["model_hash"],
                spec_hash=flight_hash(session.spec),
            )
        badges = {
            "Flight logged": True,
            "Mission complete": success,
            "Docked": success and goal == "docking",
            "Hazard survivor": success and bool(hazards),
            "Three days": streak >= 3,
            "Gold paint": values["xp"] >= 50,
        }
        unlocked = [k for k, v in badges.items() if v and k not in prior["badges"]]
        for badge in unlocked:
            d.put(c, d.badges, owner=owner, badge=badge)
        return dict(
            earned=xp, awarded=xp, unlocked=unlocked, progress=logbook(c, owner)
        )


def board(c, owner, scope, challenge):
    s = d.scores
    query = select(
        s.c.owner, d.users.c.name, s.c.challenge, s.c.score, s.c.created
    ).join(d.users, d.users.c.id == s.c.owner)
    if challenge:
        query = query.where(s.c.challenge == challenge)
    if scope == "weekly":
        query = query.where(s.c.created >= d.now() - 7 * 86400)
    if scope == "friends":
        query = query.where(
            (s.c.owner == owner)
            | s.c.owner.in_(select(d.friends.c.pilot).where(d.friends.c.owner == owner))
        )
    entries = {}
    for record in c.execute(
        query.order_by(s.c.score.desc(), s.c.created, s.c.id)
    ).mappings():
        entries.setdefault((record["owner"], record["challenge"]), dict(record))
        if len(entries) >= 100:
            break
    return list(entries.values())
