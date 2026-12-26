"""Frozen planar layouts. The baseline pilot never receives the shadow track matrix."""

import json
from dataclasses import asdict

from spaceforge_mvp.analysis.identity import digest
from spaceforge_mvp.mission.env import MissionEnv
from spaceforge_mvp.mission.params import (
    AsteroidField,
    HazardsConfig,
    MissionSpec,
    validate_spec,
)
from spaceforge_mvp.mission.policies import FlightPolicy, policy_space_for_scene
from spaceforge_mvp.mission.scene import build_scene, ROCKET_RADIUS_M
from spaceforge_mvp.mission.tracks import TrackBank, Detection, FIELDS

DEVELOPMENT = (7, 12)
EVALUATION = (13007, 17827, 20509, 28411, 33149, 47843, 52363, 61441)


def scenario(seed):
    return build_scene(
        validate_spec(
            MissionSpec(
                seed=seed,
                target_altitude_km=400,
                hazards=HazardsConfig(
                    asteroids=[AsteroidField(count=8, size="small", speed_mps=500)]
                ),
            )
        )
    )


def episode(scene, model):
    pilot = FlightPolicy.from_model(scene, model)
    if digest(pilot.to_model()) != digest(model):
        raise ValueError("Policy changed")
    env = MissionEnv(scene=scene)
    obs, _ = env.reset(seed=1)
    bank = TrackBank()
    alarm = {}
    impacts = {}
    step = 0
    while True:
        batch = []
        hidden = set()
        for idx in env._active_particles:
            body = scene.asteroids[idx]
            if (step + idx) % 19 in (0, 1):
                hidden.add(body.id)
            elif (step + idx) % 13:
                batch.append(
                    Detection(
                        body.id,
                        float(env.sim.time),
                        tuple(map(float, body.position(env.sim.time) - env.sim.pos)),
                        tuple(map(float, body.vel - env.sim.vel)),
                    )
                )
        tracks = bank.observe(float(env.sim.time), batch, hidden)
        for key, row in zip(bank.records, tracks):
            distance, _, rate, age, blocked, valid = row
            if (
                valid
                and not blocked
                and age == 0
                and rate < 0
                and distance + rate * 5 <= ROCKET_RADIUS_M
            ):
                alarm.setdefault(key, float(env.sim.time))
        obs, _, done, truncated, info = env.step(pilot.act(obs))
        for event in info["events"]:
            if "particle" in event:
                impacts[event["particle"]] = event["t"]
        step += 1
        if done or truncated:
            break
    hits = sum(0 <= impacts.get(key, -1) - t <= 5 for key, t in alarm.items())
    censored = sum(
        t + 5 > env.sim.time and key not in impacts for key, t in alarm.items()
    )
    return dict(
        seed=scene.spec.seed,
        layout_sha256=digest([asdict(p) for p in scene.asteroids]),
        success=bool(info["success"]),
        truncated=bool(truncated),
        outcome=info["outcome"],
        alarms=len(alarm),
        impacts=len(impacts),
        true_alarms=hits,
        false_alarms=len(alarm) - hits - censored,
        censored_alarms=censored,
        missed_impacts=len(impacts) - hits,
        recovery_s=None,
    )


def run():
    initial = scenario(DEVELOPMENT[0])
    model = FlightPolicy(
        initial, policy_space_for_scene(initial).initial_mean()
    ).to_model()
    rows = [episode(scenario(seed), model) for seed in EVALUATION]
    return dict(
        notice="Decision support only. Not flight certification.",
        limitations="Planar truth tracks with scheduled misses. Baseline pilot does not receive tracks. Recovery unmeasured.",
        development=DEVELOPMENT,
        held_out=EVALUATION,
        noise_seed=1,
        policy_sha256=digest(model),
        fields=FIELDS,
        rows=rows,
        failures=sum(not x["success"] and not x["truncated"] for x in rows),
        truncations=sum(x["truncated"] for x in rows),
        false_alarms=sum(x["false_alarms"] for x in rows),
    )


if __name__ == "__main__":
    print(json.dumps(run(), indent=2, allow_nan=False))
