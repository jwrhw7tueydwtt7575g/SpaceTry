# SpaceForge auto_trainer

Curriculum and hyperparameter search for the PPO/SAC trainer in `spaceforge_rl_trainer`.

- **Curriculum** (`curriculum.py`): five named stages, a 50-episode rolling window per stage,
  advance/hold/rollback thresholds from `AUTO_TRAINER_CONTRACT.md`, seeds `base_seed + episode_index`,
  state persisted to JSON. Only stage 1 (`stage1_1d`) and stage 2 (`stage2_3d_static`) have
  environments; stages 3-5 (tumbling target, debris, inspection) are names only.
- **HPO** (`hpo.py`, needs `optuna`): SQLite-backed Optuna study with a bounded trial budget across
  resumes, failed trials recorded instead of aborting, and an objective combining success, fuel,
  filter interventions and collision rate.
- **Runner** (`runner.py`) connects both to real training:
  - `trainer_train_fn(base_config, out)` turns suggested hyperparameters into a run of
    `spaceforge_rl_trainer` and returns the policy's evaluation metrics.
  - `run_curriculum(...)` alternates training and 50 evaluation episodes, lets the manager move
    stages, resumes from the previous round's policy, and stops with a reason when it reaches a
    stage that has no environment.

```bash
ros2 run spaceforge_auto_trainer spaceforge-auto-train hpo --trials 10 --timesteps 20000 --output-dir runs/hpo
ros2 run spaceforge_auto_trainer spaceforge-auto-train curriculum --rounds 5 --timesteps 50000 --output-dir runs/curriculum
```

Without ROS: `python3 -m spaceforge_auto_trainer.runner ...` with the packages on `PYTHONPATH`.

Tests run tiny real trainings (64 steps), so they check the wiring, not the learning.
