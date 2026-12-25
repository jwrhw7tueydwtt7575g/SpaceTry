"""Background training loop: population-based policy search with streamed episodes."""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Sequence

import numpy as np

from .env import OUTCOME_LABELS
from .policies import FlightPolicy, policy_space_for_scene, run_policy_episode
from .report import build_report
from .verification import compare_obstacles


def downsample_frames(frames: Sequence[Dict[str, Any]], max_frames: int = 96) -> List[Dict[str, Any]]:
    """Keep short hazard windows and stage changes visible in bounded traces."""
    if max_frames < 2:
        raise ValueError("A trace needs room for both endpoints")
    if len(frames) <= max_frames:
        return list(frames)
    selected = {0, len(frames) - 1}
    changes = {i for i in range(1, len(frames))
               if frames[i].get("flags") != frames[i-1].get("flags")
               or frames[i].get("stage") != frames[i-1].get("stage")}
    # Include both sides so a cutout or restart doesn't appear as a long
    # throttle ramp. Distribute remaining samples across the rest of the flight.
    for candidates in (changes, {i-1 for i in changes}, set(range(len(frames)))):
        slots = max_frames - len(selected)
        if slots == 0:
            break
        available = sorted(candidates - selected)
        if len(available) <= slots:
            selected.update(available)
        else:
            selected.update(available[int((i + .5) * len(available) / slots)] for i in range(slots))
    return [frames[i] for i in sorted(selected)]


def _episode_summary(attempt: int, generation: int, result: Dict[str, Any], frames: List[Dict[str, Any]]) -> Dict[str, Any]:
    return {
        "attempt": attempt,
        "generation": generation,
        "reward": round(float(result["reward"]), 3),
        "success": bool(result["success"]),
        "outcome": result.get("outcome"),
        "outcome_label": result.get("outcome_label") or OUTCOME_LABELS.get(result.get("outcome") or "", ""),
        "steps": int(result.get("steps", 0)),
        "duration_s": float(result.get("duration_s", 0.0)),
        "events": list(result.get("events", [])),
        "final": dict(result.get("final") or {}),
        "frames": frames,
    }


def train_session(session: Any, pace_s: float = 0.25) -> None:
    """Run the CEM policy search for ``session`` and save artifacts."""
    try:
        session.status = "training"
        scene = session.scene
        spec = scene.spec
        space = policy_space_for_scene(scene)
        rng = np.random.default_rng(int(spec.seed))
        mu = space.initial_mean()
        sigma = space.initial_sigma()
        lo, hi = space.bounds()
        span = hi - lo
        pop_size = 12
        elite_count = 2
        total_episodes = int(spec.episodes)
        attempt = 0
        generation = 0
        best: Dict[str, Any] = {"attempt": 0, "reward": -1e18, "success": False, "params": mu.copy()}
        session.emit({"type": "status", "status": "training", "episodes_total": total_episodes})

        while attempt < total_episodes:
            generation += 1
            k = min(pop_size, total_episodes - attempt)
            gen_results: List[Dict[str, Any]] = []
            for i in range(k):
                attempt += 1
                if i == 0 and generation > 1 and best.get("params") is not None:
                    params = np.asarray(best["params"], dtype=np.float64).copy()
                elif i == 1 and generation > 1:
                    params = mu.copy()
                else:
                    params = space.clip(mu + sigma * rng.standard_normal(space.size()))
                policy = FlightPolicy(scene, params)
                # Deterministic evaluation: every candidate flies the same mission
                # (same hazard timing and sensor-noise seed) so the search compares
                # policies fairly and the saved best model replays identically.
                result = run_policy_episode(scene, policy, seed=1, record_frames=True, cancelled=session.stop.is_set)
                frames = downsample_frames(result.get("frames") or [], max_frames=96)
                summary = _episode_summary(attempt, generation, result, frames)
                summary["peak_alt_m"] = max(f["alt"] for f in result["frames"])
                better = (bool(result["success"]), float(result["reward"])) > (
                    bool(best.get("success")), float(best.get("reward")),
                )
                if better:
                    best = {
                        "attempt": attempt,
                        "reward": round(float(result["reward"]), 3),
                        "success": bool(result["success"]),
                        "params": np.asarray(params, dtype=np.float64).copy(),
                    }
                session.save_episode(summary, {
                    "attempt": best["attempt"],
                    "reward": best["reward"],
                    "success": best["success"],
                })
                rewards = [float(ep["reward"]) for ep in session.episodes]
                successes = [1 if ep["success"] else 0 for ep in session.episodes]
                event_episode = dict(summary)
                event_episode.update(
                    {
                        "mean_reward": round(sum(rewards) / len(rewards), 2),
                        "success_rate": round(sum(successes) / len(successes), 3),
                        "best_reward": best["reward"],
                        "best_success": bool(best["success"]),
                        "best_attempt": best["attempt"],
                        "episodes_total": total_episodes,
                    }
                )
                session.emit({"type": "episode", "episode": event_episode})
                gen_results.append(
                    {
                        "attempt": attempt,
                        "generation": generation,
                        "reward": float(result["reward"]),
                        "success": bool(result["success"]),
                        "params": params,
                    }
                )
                if attempt < total_episodes and session.stop.wait(pace_s):
                    raise InterruptedError
            # ---- CEM distribution update ----
            gen_results.sort(key=lambda item: item["reward"], reverse=True)
            elites = gen_results[: max(1, min(elite_count, len(gen_results)))]
            arr = np.asarray([item["params"] for item in elites], dtype=np.float64)
            mu_new = arr.mean(axis=0)
            sigma_new = arr.std(axis=0) + 0.015 * span
            mu = space.clip(mu_new)
            sigma = np.maximum(0.5 * sigma + 0.5 * sigma_new, 0.015 * span)

        # ---- final deterministic replay of the best saved policy ----
        best_policy = FlightPolicy(scene, best["params"])
        final_replay = run_policy_episode(scene, best_policy, seed=1, record_frames=True, cancelled=session.stop.is_set)
        final_frames = downsample_frames(final_replay.get("frames") or [], max_frames=140)
        final_replay_public = {
            "attempt": best["attempt"],
            "success": bool(final_replay["success"]),
            "outcome": final_replay.get("outcome"),
            "outcome_label": final_replay.get("outcome_label", ""),
            "reward": final_replay.get("reward"),
            "steps": final_replay.get("steps"),
            "duration_s": final_replay.get("duration_s"),
            "events": final_replay.get("events", []),
            "final": final_replay.get("final"),
            "frames": final_frames,
        }
        report = build_report(
            scene=scene,
            episodes=session.episodes,
            best={"attempt": best["attempt"], "reward": best["reward"], "success": best["success"], "params": best["params"]},
            initial_params=space.initial_mean(),
            final_replay=final_replay,
        )
        report["obstacle_comparison"] = compare_obstacles(scene,best_policy,final_replay,session.stop.is_set)
        session.emit({"type": "status", "status": "training", "task": "Saving highlights"})
        session.generate_highlights(report)
        session.best_params = [float(v) for v in best["params"]]
        session.finish(best_policy, report, final_replay_public)
    except InterruptedError:
        session.interrupt()
    except Exception:
        logging.getLogger(__name__).exception("Training failed in %s", session.id)
        session.interrupt("Training stopped unexpectedly. Completed attempts are still available.")
