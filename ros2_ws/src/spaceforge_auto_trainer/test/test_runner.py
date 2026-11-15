"""HPO and curriculum against real (tiny) training runs, not stubs."""
import pytest

from spaceforge_auto_trainer.curriculum import CurriculumManager
from spaceforge_auto_trainer.runner import run_curriculum, trainer_train_fn
from spaceforge_rl_trainer.config import TrainerConfig


def _tiny(tmp_path):
    return TrainerConfig(total_timesteps=64, ppo_n_steps=32, ppo_batch_size=16, eval_freq=0, checkpoint_freq=64,
                         eval_episodes=1, max_steps=50, tensorboard=False, output_dir=str(tmp_path / "base"))


def test_train_fn_trains_and_returns_the_four_metrics(tmp_path):
    metrics = trainer_train_fn(_tiny(tmp_path), str(tmp_path / "trials"))(
        {"learning_rate": 3e-4, "gamma": 0.99, "batch_size": 16, "n_steps": 32})
    assert set(metrics) == {"success_rate", "avg_fuel_used", "avg_overrides_per_episode", "avg_collision_risk"}
    assert (tmp_path / "trials" / "trial_001" / "policy_final.zip").is_file()


def test_hpo_study_runs_real_training(tmp_path):
    optuna = pytest.importorskip("optuna")  # noqa: F841
    from spaceforge_auto_trainer.hpo import HPOConfig, run_study
    config = HPOConfig(n_trials=1, storage_path=str(tmp_path / "study.db"), output_dir=str(tmp_path / "hpo"), seed=0,
                       search=__import__("spaceforge_auto_trainer").SearchSpace(batch_choices=(16,), ppo_n_steps_choices=(32,)))
    report = run_study(config, trainer_train_fn(_tiny(tmp_path), str(tmp_path / "trials")))
    assert report["n_complete"] == 1 and report["best"] is not None


def test_curriculum_trains_records_and_persists(tmp_path):
    manager = CurriculumManager(base_seed=10, window_size=2)
    report = run_curriculum(_tiny(tmp_path), manager, str(tmp_path / "cur"), max_rounds=2,
                            state_path=str(tmp_path / "cur" / "state.json"))
    assert len(report["rounds"]) == 2 and manager.episode_index == 4
    assert CurriculumManager.load(tmp_path / "cur" / "state.json").episode_index == 4


def test_curriculum_stops_at_a_stage_without_an_environment(tmp_path):
    manager = CurriculumManager(stage="stage3_tumbling_target", window_size=2)
    report = run_curriculum(_tiny(tmp_path), manager, str(tmp_path / "cur"), max_rounds=3)
    assert report["rounds"] == [] and "no environment" in report["stop_reason"]
