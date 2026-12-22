"""Post-training report and concrete rocket-improvement recommendations."""
from __future__ import annotations

from collections import Counter
from typing import Any, Dict, List, Mapping, Optional, Sequence

from .env import OUTCOME_LABELS
from .avatars import AVATARS
from .params import MissionSpec, validate_spec
from .scene import MissionScene

ROCKET_ORDER = ["light", "medium", "heavy"]


def _team_label(code: Optional[str]) -> str:
    if not code:
        return "Unknown"
    return OUTCOME_LABELS.get(code, code.replace("_", " ").title())


def _episode_max_alt(episode: Mapping[str, Any]) -> float:
    if "peak_alt_m" in episode:
        return float(episode["peak_alt_m"])
    frames = episode.get("frames") or []
    if frames:
        return max(float(f.get("alt", 0.0)) for f in frames)
    final = episode.get("final") or {}
    return float(final.get("alt", 0.0))


def _episode_final(episode: Mapping[str, Any]) -> Dict[str, Any]:
    return dict(episode.get("final") or {})


def _avg(values: Sequence[float]) -> float:
    return float(sum(values) / len(values)) if values else 0.0


def _moving(values: Sequence[float], window: int) -> List[float]:
    out: List[float] = []
    for i in range(len(values)):
        start = max(0, i - window + 1)
        chunk = values[start : i + 1]
        out.append(round(sum(chunk) / len(chunk), 3))
    return out


def build_training_curves(episodes: Sequence[Mapping[str, Any]]) -> Dict[str, Any]:
    attempts = [int(ep["attempt"]) for ep in episodes]
    rewards = [float(ep["reward"]) for ep in episodes]
    successes = [1 if ep.get("success") else 0 for ep in episodes]
    window = max(1, min(10, len(episodes)))
    return {
        "attempts": attempts,
        "rewards": [round(r, 3) for r in rewards],
        "success": successes,
        "moving_reward": _moving(rewards, window),
        "moving_success_rate": _moving(successes, window),
        "window": window,
    }


def _generation_slices(episodes: Sequence[Mapping[str, Any]]) -> List[List[Mapping[str, Any]]]:
    gens: Dict[int, List[Mapping[str, Any]]] = {}
    for ep in episodes:
        gens.setdefault(int(ep.get("generation", 1)), []).append(ep)
    return [gens[g] for g in sorted(gens)]


def _learned_points(
    scene: MissionScene,
    episodes: Sequence[Mapping[str, Any]],
    best: Mapping[str, Any],
    final_replay: Optional[Mapping[str, Any]],
) -> List[str]:
    spec = scene.spec
    kind = scene.kind
    points: List[str] = []
    if not episodes:
        return points
    gens = _generation_slices(episodes)
    first_gen = gens[0] if gens else []
    last_gen = gens[-1] if gens else []
    n = len(episodes)
    first_success = next((int(ep["attempt"]) for ep in episodes if ep.get("success")), None)
    total_success = sum(1 for ep in episodes if ep.get("success"))

    first_rate = sum(1 for ep in first_gen if ep.get("success")) / max(1, len(first_gen))
    last_rate = sum(1 for ep in last_gen if ep.get("success")) / max(1, len(last_gen))
    first_reward = _avg([float(ep["reward"]) for ep in first_gen])
    last_reward = _avg([float(ep["reward"]) for ep in last_gen])

    if total_success == 0:
        points.append(
            f"None of the {n} attempts reached the goal yet. The best try scored {float(best.get('reward', 0)):.0f} "
            "points before failing."
        )
    else:
        if first_rate < last_rate:
            points.append(
                f"Success rate climbed from {first_rate * 100:.0f}% in the first group of tries to "
                f"{last_rate * 100:.0f}% in the last group."
            )
        elif last_rate >= 0.5:
            points.append(
                f"{last_rate * 100:.0f}% of the final group of tries reached the goal."
            )
        if first_success is not None:
            points.append(f"The first successful flight happened on attempt {first_success}.")
        if abs(last_reward - first_reward) >= 2.0:
            verb = "rose" if last_reward > first_reward else "settled"
            points.append(
                f"Average score {verb} from {first_reward:.0f} to {last_reward:.0f} points during training."
            )

    # early vs late behaviour
    early_alts = [_episode_max_alt(ep) for ep in first_gen]
    late_alts = [_episode_max_alt(ep) for ep in last_gen]
    early_fuel = [_episode_final(ep).get("fuel", 0.0) for ep in first_gen]
    late_fuel = [_episode_final(ep).get("fuel", 0.0) for ep in last_gen]
    if len(gens) > 1 and kind in ("launch", "transfer") and early_alts and late_alts:
        early_alt = _avg(early_alts) / 1000.0
        late_alt = _avg(late_alts) / 1000.0
        direction = "rose" if late_alt >= early_alt else "settled"
        points.append(
            f"Average peak altitude {direction} from about {early_alt:.0f} km to {late_alt:.0f} km."
        )
    if early_fuel and late_fuel and _avg(late_fuel) > _avg(early_fuel) + 0.02:
        points.append(
            f"The final group finished with {_avg(late_fuel) * 100:.0f}% fuel on average "
            f"instead of {_avg(early_fuel) * 100:.0f}%."
        )

    early_outcomes = Counter(str(ep.get("outcome") or "") for ep in first_gen if not ep.get("success"))
    if early_outcomes:
        top_code, top_count = early_outcomes.most_common(1)[0]
        points.append(
            f"Most common early failure — {_team_label(top_code)} ({top_count} of {len(first_gen)} attempts)."
        )

    # qualitative parameter learning compared with the initial policy mean
    from .policies import POLICY_SPACES

    policy_kind = kind
    space = POLICY_SPACES[policy_kind]
    init = {name: float(space.mean0[i]) for i, name in enumerate(space.names)}
    learned = (
        {name: float(best["params"][i]) for i, name in enumerate(space.names)}
        if best.get("params") is not None
        else {}
    )
    if learned:
        if policy_kind == "launch":
            if learned.get("turn_alt", 0) < init["turn_alt"] * 0.85:
                points.append(
                    "It learned to pitch over toward horizontal earlier in the climb, wasting less thrust fighting gravity."
                )
            elif learned.get("turn_alt", 0) > init["turn_alt"] * 1.15:
                points.append("It learned to climb more steeply before turning toward horizontal.")
            if learned.get("pitch_alt", 0) < init["pitch_alt"] * 0.85:
                points.append("It started building horizontal speed at a lower altitude.")
            if learned.get("tau", 0) < init["tau"] * 0.85:
                points.append("It held a more energetic climb rate on the way up.")
            elif learned.get("tau", 0) > init["tau"] * 1.15:
                points.append("It climbed more gently, giving the engines time to accelerate horizontally.")
        elif policy_kind == "landing":
            if learned.get("brake_frac", 0) > init["brake_frac"] * 1.1:
                points.append("It learned to start the braking burn earlier and descend more cautiously.")
            if learned.get("tilt_limit", 0) < init["tilt_limit"] * 0.85:
                points.append("It kept the rocket more upright during the landing burn.")
            if learned.get("v_final", 0) < init["v_final"] * 0.85:
                points.append("It learned to slow down for a gentler touchdown.")
        elif policy_kind == "transfer":
            points.append(f"The best policy scaled the insertion burn to {learned['throttle_gain']:.2f} times the requested acceleration.")
        elif policy_kind == "docking":
            points.append(f"The best pilot targeted {learned['cruise']:.2f} m/s, then eased off over the final "
                          f"{learned['cruise'] * learned['glide_time']:.1f} m.")

    if final_replay:
        if final_replay.get("success"):
            if kind == "docking":
                points.append(f"The saved pilot docked at {final_replay['final']['speed']:.3f} m/s, below the 0.1 m/s limit.")
            elif kind == "landing":
                points.append(
                    f"The saved model lands cleanly with a touchdown speed of about "
                    f"{abs(float((final_replay.get('final') or {}).get('vr', 0))):.1f} m/s "
                    f"and {float((final_replay.get('final') or {}).get('fuel', 0)) * 100:.0f}% fuel left."
                )
            else:
                final = final_replay.get("final") or {}
                points.append(
                    f"The saved model reaches a stable orbit: final altitude about "
                    f"{float(final.get('alt', 0)) / 1000:.0f} km with {float(final.get('fuel', 0)) * 100:.0f}% fuel left."
                )
    if spec.hazards.has_any:
        impacts = sum(any("particle" in e for e in ep["events"]) for ep in episodes)
        points.append(f"{impacts} of {n} attempts had at least one asteroid or debris impact.")
    return points[:8]


def _recommendations(
    scene: MissionScene,
    episodes: Sequence[Mapping[str, Any]],
    failure_counts: Counter,
    best: Mapping[str, Any],
) -> List[Dict[str, Any]]:
    spec = scene.spec
    mods = spec.mods
    hazards = spec.hazards
    recs: List[Dict[str, Any]] = []
    n = max(1, len(episodes))
    success_count = sum(1 for ep in episodes if ep.get("success"))
    success_rate = success_count / n
    fuel_out = failure_counts.get("fuel_out", 0)
    engine_fail_crash = failure_counts.get("engine_failure", 0)
    asteroid_hits = failure_counts.get("asteroid_collision", 0)
    debris_hits = failure_counts.get("debris_hit", 0)
    storm = failure_counts.get("solar_storm", 0)
    timeouts = failure_counts.get("timeout", 0)
    crashes = failure_counts.get("crashed", 0) + failure_counts.get("crash_landing", 0) + failure_counts.get("missed_pad", 0)

    if scene.kind == "docking" and not mods.soft_capture:
        recs.append({"id": "soft_capture", "title": "Add a docking speed limiter",
                     "reason": f"{failure_counts['station_collision']} of {n} attempts arrived too fast. "
                               "Use the backup brake inside the last five metres.",
                     "changes": {"mods": {"soft_capture": True}},
                     "summary": "Brake above the docking speed envelope"})
    if mods.fuel_capacity_mult < 1.6 and (fuel_out > 0 or hazards.fuel_leak or (success_rate < 0.5 and scene.kind != "docking")):
        mult = round(min(1.6, mods.fuel_capacity_mult * 1.15), 3)
        reason_bits = []
        if fuel_out:
            reason_bits.append(f"{fuel_out} of {n} attempts ran out of fuel")
        if hazards.fuel_leak:
            reason_bits.append("the mission includes a fuel leak")
        if not reason_bits:
            reason_bits.append("more propellant leaves a bigger safety margin for the climb")
        recs.append(
            {
                "id": "more_fuel",
                "title": "Add 15% more fuel",
                "reason": "; ".join(reason_bits).capitalize() + ".",
                "changes": {"mods": {"fuel_capacity_mult": mult}},
                "summary": "Bigger tanks, +15% propellant",
            }
        )

    # 2. Backup engine
    if hazards.engine_failure and not mods.redundant_engines:
        count = engine_fail_crash
        recs.append(
            {
                "id": "redundant_engines",
                "title": "Add a backup engine (redundant engines)",
                "reason": (
                    f"Engine failure at {hazards.engine_failure_time_s or 60:.0f} s shuts the engine off"
                    + (f" and {count} attempts crashed afterwards" if count else "")
                    + ". Redundant engines keep 55% of thrust when one engine fails."
                ),
                "changes": {"mods": {"redundant_engines": True}},
                "summary": "Backup engine keeps 55% thrust during a failure",
            }
        )

    # 3. Better sensors
    if hazards.sensor_failure and not mods.better_sensors:
        recs.append(
            {
                "id": "better_sensors",
                "title": "Fit better sensors",
                "reason": "Sensor failure feeds noisy readings during the flight; better sensors cut that noise in half.",
                "changes": {"mods": {"better_sensors": True}},
                "summary": "Half the sensor noise during failures and storms",
            }
        )

    # 4. Shield
    if (asteroid_hits or debris_hits or storm or (hazards.solar_storm and hazards.has_any)) and not mods.shield:
        hit_total = asteroid_hits + debris_hits
        if hit_total == 1:
            reason = "1 attempt was destroyed by an impact"
        elif hit_total > 1:
            reason = f"{hit_total} attempts were destroyed by impacts"
        else:
            reason = "Asteroids, debris or the solar storm can damage the hull"
        if storm:
            storm_bit = "1 was lost in the solar storm" if storm == 1 else f"{storm} were lost in the solar storm"
            reason += (" and " + storm_bit) if hit_total else ("; " + storm_bit)
        recs.append(
            {
                "id": "shield",
                "title": "Add a protective shield",
                "reason": reason[0].upper() + reason[1:] + ". A shield reduces impact and radiation damage.",
                "changes": {"mods": {"shield": True}},
                "summary": "Less impact and storm damage",
            }
        )

    # 5. Stronger hull
    if (asteroid_hits or debris_hits or hazards.asteroids or hazards.debris) and mods.hull_mult < 2.5:
        hull = round(min(2.5, mods.hull_mult * 1.4), 3)
        hit_total = asteroid_hits + debris_hits
        if hit_total == 1:
            hull_reason = "1 attempt ended in hull failure from an impact. "
        elif hit_total > 1:
            hull_reason = f"{hit_total} attempts ended in hull failure from impacts. "
        else:
            hull_reason = "The mission flies through asteroid fields or debris. "
        recs.append(
            {
                "id": "stronger_hull",
                "title": "Use a stronger hull (+40%)",
                "reason": hull_reason
                + "A stronger hull absorbs 40% more damage before the rocket breaks up.",
                "changes": {"mods": {"hull_mult": hull}},
                "summary": "40% more impact damage absorbed",
            }
        )

    # 6. Better engine if never successful or many timeouts / crashes
    if scene.kind != "docking" and (success_rate < 0.6 and (timeouts or crashes or success_rate == 0)) and mods.thrust_mult < 1.6:
        thrust = round(min(1.6, mods.thrust_mult * 1.15), 3)
        attempts_stuck = timeouts + crashes
        if attempts_stuck == 1:
            stuck_reason = "1 attempt ran out of time or fell back before reaching the goal. "
        elif attempts_stuck > 1:
            stuck_reason = f"{attempts_stuck} attempts ran out of time or fell back before reaching the goal. "
        else:
            stuck_reason = "The rocket has not reliably reached its goal yet. "
        recs.append(
            {
                "id": "better_engine",
                "title": "Upgrade engine thrust (+15%)",
                "reason": stuck_reason
                + "A stronger engine climbs out of gravity and atmosphere faster.",
                "changes": {"mods": {"thrust_mult": thrust}},
                "summary": "+15% engine thrust",
            }
        )

    # 7. Different staging / bigger rocket
    if scene.kind != "docking" and success_rate < 0.5 and spec.rocket_type != "heavy":
        nxt = ROCKET_ORDER[min(len(ROCKET_ORDER) - 1, ROCKET_ORDER.index(spec.rocket_type) + 1)]
        recs.append(
            {
                "id": "different_staging",
                "title": f"Switch to a different staging setup ({nxt} rocket)",
                "reason": f"Only {success_count} of {n} attempts succeeded with the {spec.rocket_type} rocket. "
                f"The {nxt} rocket carries more propellant and stages, giving this mission more margin and speed.",
                "changes": {"spec": {"rocket_type": nxt}},
                "summary": f"Use the {nxt} rocket",
            }
        )

    # 8. Lighter payload
    if scene.kind != "docking" and spec.payload_kg > 200 and (success_rate < 0.6 or fuel_out or timeouts):
        payload = round(max(100.0, spec.payload_kg * 0.7))
        recs.append(
            {
                "id": "reduce_payload",
                "title": "Trim the payload by 30%",
                "reason": f"The payload is {spec.payload_kg:.0f} kg; every kilogram costs fuel. "
                f"Cutting it to {payload:.0f} kg lets the rocket accelerate faster.",
                "changes": {"spec": {"payload_kg": payload}},
                "summary": f"Payload {spec.payload_kg:.0f} kg → {payload:.0f} kg",
            }
        )

    if not recs:
        # mission already succeeds reliably: offer a sensible margin improvement
        if mods.fuel_capacity_mult < 1.6:
            recs.append(
                {
                    "id": "more_fuel",
                    "title": "Add a little extra fuel margin",
                    "reason": f"The rocket already succeeds in {success_count} of {n} attempts; "
                    "15% more fuel gives extra margin for harder hazards or lower fuel settings.",
                    "changes": {"mods": {"fuel_capacity_mult": round(min(1.6, mods.fuel_capacity_mult * 1.15), 3)}},
                    "summary": "Extra fuel margin, +15% propellant",
                }
            )
        elif spec.payload_kg > 150:
            recs.append(
                {
                    "id": "reduce_payload",
                    "title": "Trim the payload by 30%",
                    "reason": f"With {spec.payload_kg:.0f} kg of payload the mission is already reliable; "
                    "a lighter payload makes it even more forgiving.",
                    "changes": {"spec": {"payload_kg": round(max(100.0, spec.payload_kg * 0.7))}},
                    "summary": "Lighter payload",
                }
            )

    # keep a compact list of the most useful suggestions
    return recs[:5]


def apply_recommendations(spec: MissionSpec, report: Mapping[str, Any], ids: Sequence[str]) -> MissionSpec:
    data = spec.to_dict()
    applied_map = {rec["id"]: rec for rec in report.get("improvements", [])}
    applied_titles: List[str] = []
    for rec_id in ids:
        rec = applied_map.get(rec_id)
        if rec is None:
            continue
        changes = rec.get("changes") or {}
        for key, value in (changes.get("spec") or {}).items():
            data[key] = value
        for key, value in (changes.get("mods") or {}).items():
            data.setdefault("mods", {})[key] = value
        if rec_id not in data.get("improvements", []):
            data.setdefault("improvements", []).append(rec_id)
        applied_titles.append(rec.get("title", rec_id))
    new_spec = MissionSpec.from_dict(data)
    if applied_titles:
        new_spec.assumptions = list(new_spec.assumptions) + [
            "Design change applied: " + title for title in applied_titles
        ]
    return validate_spec(new_spec)


def build_report(
    scene: MissionScene,
    episodes: Sequence[Mapping[str, Any]],
    best: Mapping[str, Any],
    initial_params: Optional[Sequence[float]] = None,
    final_replay: Optional[Mapping[str, Any]] = None,
) -> Dict[str, Any]:
    spec = scene.spec
    curves = build_training_curves(episodes)
    failure_counts: Counter = Counter()
    for ep in episodes:
        if not ep.get("success"):
            failure_counts[str(ep.get("outcome") or "unknown")] += 1
    total = max(1, len(episodes))
    failure_breakdown = [
        {
            "outcome": code,
            "label": _team_label(code),
            "count": count,
            "share": round(count / total, 3),
        }
        for code, count in failure_counts.most_common()
    ]
    success_count = sum(1 for ep in episodes if ep.get("success"))
    recent = list(episodes)[-max(1, min(12, len(episodes))):]
    recent_success = sum(1 for ep in recent if ep.get("success")) / max(1, len(recent))

    replay_summary: Dict[str, Any] = {}
    if final_replay:
        replay_summary = {
            "success": bool(final_replay.get("success")),
            "outcome": final_replay.get("outcome"),
            "outcome_label": final_replay.get("outcome_label", ""),
            "reward": final_replay.get("reward"),
            "steps": final_replay.get("steps"),
            "duration_s": final_replay.get("duration_s"),
            "events": final_replay.get("events", []),
            "final": final_replay.get("final"),
        }
    final_performance = {
        "attempts": len(episodes),
        "successes": success_count,
        "success_rate": round(success_count / total, 3),
        "recent_success_rate": round(recent_success, 3),
        "best_reward": round(float(best.get("reward", 0.0)), 2) if best else 0.0,
        "best_attempt": best.get("attempt") if best else None,
        "mean_reward": round(_avg([float(ep["reward"]) for ep in episodes]), 2),
        "final_replay": replay_summary,
    }
    learning_points = _learned_points(scene, episodes, best, final_replay)
    recommendations = _recommendations(scene, episodes, failure_counts, best)

    from .vision.detector import detector
    vision = detector().metadata()
    card = vision.get("model") or {}
    analysis = scene.analysis
    f = analysis["feasibility"]
    final = final_replay.get("final", {}) if final_replay else {}
    for suggestion in recommendations:
        suggestion["evidence"] = (f"Δv margin {f['margin_mps']:+.0f} m/s · initial TWR {f['twr']:.2f} · "
                                  f"replay fuel {final.get('fuel',0):.1%} · hull {final.get('health',0):.1%}")

    report: Dict[str, Any] = {
        "schema_version": 3, **analysis, "provenance": spec.provenance,
        "vision": {"backend": vision["backend"], "classes": vision["classes"],
                   "model": card.get("name"), "sha256": card.get("sha256"), "purpose": "Optional replay overlay. The pilot trains on telemetry."},
        "videos": [],
        "mission": {
            "summary": spec.summary_text(),
            "prompt": spec.prompt,
            "assumptions": list(spec.assumptions),
            "kind": scene.kind,
            "target": spec.target,
            "body": scene.body.name,
            "rocket": scene.rocket.name,
            "rocket_type": spec.rocket_type,
            "avatar": spec.avatar,
            "avatar_name": AVATARS[spec.avatar]["name"],
            "rocket_livery": spec.rocket_livery,
            "goal_type": spec.goal_type,
            "hazard_timeline": scene.hazard_schedule["timeline"],
            "difficulty": spec.difficulty,
            "time_limit_s": scene.time_limit_s,
            "target_altitude_km": scene.target_altitude_m / 1000,
            "landing_precision_m": scene.pad_radius_m if scene.kind == "landing" else None,
            "skybox_theme": spec.skybox_theme,
            "camera_default": spec.camera_default,
            "sound_enabled": spec.sound_enabled,
            "seed": spec.seed,
            "episodes_requested": spec.episodes,
            "hazards": spec.hazards.to_dict(),
            "mods": spec.mods.to_dict(),
        },
        "rocket": scene.rocket_stats(),
        "curves": curves,
        "failure_breakdown": failure_breakdown,
        "final_performance": final_performance,
        "what_learned": learning_points,
        "improvements": recommendations,
    }
    return report
