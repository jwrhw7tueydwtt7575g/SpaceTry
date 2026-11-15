"""Run HPO studies and the curriculum against real training (spaceforge_rl_trainer).

``trainer_train_fn`` turns suggested hyperparameters into a TrainerConfig, trains,
evaluates on fixed seeds and returns the four metrics ``run_study`` scores.
``run_curriculum`` trains stage by stage, feeds every evaluation episode to a
CurriculumManager, and moves on, holds or rolls back as the manager decides.
Only stages with an environment (``spaceforge_rl_trainer.baselines.SCENARIOS``)
can be trained; reaching a stage without one stops the run with a reason.

CLI: ``spaceforge-auto-train hpo ...`` or ``spaceforge-auto-train curriculum ...``.
"""
from dataclasses import replace
from pathlib import Path
from typing import Any, Callable, Dict, Optional
import argparse
import json

from .curriculum import STAGES, CurriculumManager
from .hpo import HPOConfig, run_study


def _metrics(report_policy: Dict[str, Any]) -> Dict[str, float]:
    return {
        "success_rate": float(report_policy["success_rate"]),
        "avg_fuel_used": float(report_policy["avg_fuel_used"]),
        "avg_overrides_per_episode": float(report_policy["avg_overrides_per_episode"]),
        "avg_collision_risk": float(report_policy["avg_collision_risk"]),
    }


def trainer_train_fn(base_config, output_root: str) -> Callable[[Dict[str, Any]], Dict[str, float]]:
    """HPO params -> train with spaceforge_rl_trainer -> policy metrics on the evaluation seeds."""
    from spaceforge_rl_trainer.trainer import train
    counter = {"trial": 0}

    def train_fn(params: Dict[str, Any]) -> Dict[str, float]:
        counter["trial"] += 1
        mapping = {"learning_rate": "learning_rate", "gamma": "gamma"}
        values = {mapping[k]: v for k, v in params.items() if k in mapping}
        if base_config.algorithm == "PPO":
            values["ppo_batch_size"] = int(params["batch_size"])
            values["ppo_n_steps"] = int(params["n_steps"])
        else:
            values["sac_batch_size"] = int(params["batch_size"])
            values["sac_buffer_size"] = int(params["buffer_size"])
        config = replace(base_config, output_dir=str(Path(output_root) / f"trial_{counter['trial']:03d}"), **values)
        _, report = train(config)
        return _metrics(report["policy"])

    return train_fn


def run_curriculum(base_config, manager: CurriculumManager, output_root: str, max_rounds: int,
                   state_path: Optional[str] = None) -> Dict[str, Any]:
    """Alternate training and evaluation; the manager decides the stage after each round."""
    from spaceforge_rl_trainer.baselines import SCENARIOS, evaluate_controller
    from spaceforge_rl_trainer.trainer import action_limits_from_config, train

    history = []
    model_path = ""
    stop_reason = f"completed {max_rounds} rounds"
    for round_index in range(max_rounds):
        stage = manager.current_stage
        if stage not in SCENARIOS:
            stop_reason = f"stage {stage} has no environment yet (implemented: {', '.join(SCENARIOS)})"
            break
        config = replace(base_config, scenario=stage, resume=model_path,
                         output_dir=str(Path(output_root) / f"round_{round_index:03d}_{stage}"))
        model, _ = train(config)
        model_path = str(Path(config.output_dir) / "policy_final.zip")
        transition = None
        for _ in range(manager.window_size):
            episode = evaluate_controller(model, stage, 1, manager.next_seed, config.max_steps,
                                          action_limits=action_limits_from_config(config),
                                          sensor_timeout_s=config.sensor_timeout_s)
            transition = manager.record_outcome(episode["success_rate"] >= 1.0, episode["avg_fuel_used"],
                                                int(episode["safety_overrides"]), episode["avg_collision_risk"]) or transition
        metrics = manager.window_metrics()
        history.append({"round": round_index, "stage": stage, "checkpoint": model_path,
                        "transition": transition.to_dict() if transition else None,
                        "window": metrics.to_dict() if metrics else None})
        if state_path:
            manager.save(state_path)
    return {"final_stage": manager.current_stage, "rounds": history, "stop_reason": stop_reason,
            "stages": list(STAGES)}


def main(argv=None) -> int:
    from spaceforge_rl_trainer.config import TrainerConfig
    parser = argparse.ArgumentParser(description="SpaceForge HPO and curriculum runs on real training")
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("hpo", "curriculum"):
        p = sub.add_parser(name)
        p.add_argument("--config", help="rl_trainer YAML/JSON config used as the base")
        p.add_argument("--timesteps", type=int, default=20000)
        p.add_argument("--eval-episodes", type=int, default=20)
        p.add_argument("--output-dir", default=f"runs/auto_{name}")
    sub.choices["hpo"].add_argument("--trials", type=int, default=10)
    sub.choices["hpo"].add_argument("--algorithm", choices=("PPO", "SAC"), default="PPO")
    sub.choices["hpo"].add_argument("--seed", type=int, default=0)
    sub.choices["curriculum"].add_argument("--rounds", type=int, default=5)
    sub.choices["curriculum"].add_argument("--window", type=int, default=50)
    sub.choices["curriculum"].add_argument("--base-seed", type=int, default=0)
    args = parser.parse_args(argv)
    base = TrainerConfig.from_file(args.config) if args.config else TrainerConfig()
    base = replace(base, total_timesteps=args.timesteps, eval_episodes=args.eval_episodes, eval_freq=0, tensorboard=False)
    out = Path(args.output_dir)
    if args.command == "hpo":
        base = replace(base, algorithm=args.algorithm)
        config = HPOConfig(algorithm=args.algorithm, n_trials=args.trials, storage_path=str(out / "study.db"),
                           output_dir=str(out), seed=args.seed, stage=base.scenario)
        report = run_study(config, trainer_train_fn(base, str(out / "trials")))
        print(json.dumps({"best": report["best"], "n_complete": report["n_complete"], "n_failed": report["n_failed"]}, indent=2))
    else:
        manager = CurriculumManager(base_seed=args.base_seed, window_size=args.window)
        report = run_curriculum(base, manager, str(out), args.rounds, state_path=str(out / "curriculum.json"))
        out.mkdir(parents=True, exist_ok=True)
        (out / "curriculum_report.json").write_text(json.dumps(report, indent=2))
        print(json.dumps({"final_stage": report["final_stage"], "stop_reason": report["stop_reason"]}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
