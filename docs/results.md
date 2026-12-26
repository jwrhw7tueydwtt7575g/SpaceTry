# Results

Measured with Python 3.11-3.12, numpy 1.26.4, Stable-Baselines3 2.9.0 and CPU torch, at the default
0.1 m/s² per unit command and 1 s step. Commands run from the repository root with the package
installed (`pip install -e .`).

## Recorded scenarios

`python3 -m spaceforge_mvp.viz.scenarios` writes these traces to `spaceforge_mvp/viz/scenarios/`.
For the direct-thrust runs, closest approach and speed come from replaying the commands at 10 ms, because
a 1 s step can jump over the 0.5 m capture sphere.

| Trace | Pilot | Filter | Seed | Steps | Start range | Δv (m/s) | Filter actions | Outcome |
|---|---|---|---|---|---|---|---|---|
| `docking` | glideslope | v1 | 42 | 98 | 14.33 m | 1.381 | 0 | docked |
| `rl_policy` | PPO | v1 | 42 | 208 | 18.22 m | 2.148 | 0 | docked |
| `hot_open` | direct | off | 7 | 11 | 6.00 m | 1.106 | 0 | collision: 4 cm at 1.10 m/s |
| `hot_v1` | direct | v1 | 7 | 14 | 6.00 m | 0.500 | 9 | collision: 26 cm at 0.50 m/s |
| `hot_v2` | direct | v2 | 7 | 72 | 6.00 m | 0.595 | 69 | docked: 48 cm at 0.017 m/s |

## Glideslope

```bash
python3 -c "
from spaceforge_mvp.control.glideslope import glideslope_action
from spaceforge_mvp.viz.record import record_episode
runs = [record_episode(glideslope_action, seed=s, safety='v1')['summary'] for s in range(200)]
print(sum(r['success'] for r in runs), sum(r['steps'] for r in runs) / 200, sum(r['overrides'] for r in runs))"
```

200/200 docked, 107.2 steps on average, 0 filter actions. On seeds 5000-5499: 500/500 under both
v1 and v2, 0 filter actions.

## PPO policy

```bash
python3 -m spaceforge_mvp.eval.run_eval --checkpoint checkpoints/ppo_spacecraft_final.zip --episodes 50
```

| Evaluation | Result |
|---|---|
| `run_eval`, seeds 42-91 | 100% docked, fuel 0.0241, 205.8 steps, 3 filter actions in total |
| Seeds 5000-5499, filter off / v1 / v2 | 500/500 docked each, 0 collisions |
| Fastest entry into the 5 m zone, same seeds | off and v1: 0.958 m/s; v2: 0.194 m/s, 10.8 takeovers per flight, 190 steps |
| Against the glideslope | slower (206 vs 107 steps), more fuel (0.024 vs 0.014) |
| Held-out success of the snapshots of one run (50k to 300k steps) | 100, 58, 31, 1, 86, 98% |

The checkpoint was chosen on seeds 1000-1099, which are not used for any number above.

## Direct law against each filter

From the Monte Carlo tab of the browser simulator, 250 starts uniformly within ±6 m per axis:

| Filter | Docked | Collisions |
|---|---|---|
| off | 0 | 247 |
| v1 | 0 | 137 |
| v2 | 250 | 0 |

![Monte Carlo tab, direct law under v2](images/lab-montecarlo.png)

## Validation matrix

```bash
PYTHONPATH=.:ros2_ws/src/spaceforge_rl_env:ros2_ws/src/spaceforge_mission_ctrl:ros2_ws/src/spaceforge_llm_planner:ros2_ws/src/spaceforge_auto_trainer:ros2_ws/src/spaceforge_perception \
  python3 -m spaceforge_mvp.eval.validation_matrix --episodes 120 --seed 0 [--controller ppo]
```

Without the ROS packages on the path, the perception, LLM and curriculum probes report
`unavailable`. Both controllers fly on the observed state, so sensor noise and sensor freezes reach
them. Filter v1 throughout.

Levels: *randomized* is mass 0.8-1.2 kg, thruster effectiveness ±10%, thrust noise and position and
velocity sensor noise; *faults* is a thrust bias, 2% command dropout, 2% sensor freeze and a fuel
leak.

**Glideslope, 120 random starts per level:**

| Level | Docked | Collisions | Fuel mean (max) | Δv mean | Filter actions |
|---|---|---|---|---|---|
| nominal | 120/120 | 0 | 0.0141 (0.0174) | 1.411 m/s | 0 |
| randomized | 120/120 | 0 | 0.0314 (0.0402) | 3.162 m/s | 0 |
| faults | 120/120 | 0 | 0.0365 (0.0463) | 1.530 m/s | 0 |

Sensor noise more than doubles the glideslope's Δv: it chases the noise in the velocity estimate.

**Shipped PPO policy, same starts:**

| Level | Docked | Collisions | Fuel mean (max) | Δv mean | Filter actions per flight |
|---|---|---|---|---|---|
| nominal | 120/120 | 0 | 0.0246 (0.0457) | 2.459 m/s | 0.025 |
| randomized | 120/120 | 0 | 0.0345 (0.0640) | 3.643 m/s | 0.025 |
| faults | 120/120 | 0 | 0.0662 (0.0903) | 2.773 m/s | 0.017 |

The policy was trained without randomization or faults and still docks every start at every level,
at about twice the glideslope's fuel under faults.

**Pose from keypoints, 120 random poses, targets 2-10 m away** (four coplanar keypoints, IPPE):

| Keypoint noise | Mean error | p95 | Max | Failed solves |
|---|---|---|---|---|
| 0 px | 1.1e-14 m | 3.9e-14 m | 6.0e-14 m | 0 |
| 0.5 px | 0.038 m | 0.135 m | 0.183 m | 0 |
| 1.0 px | 0.078 m | 0.273 m | 0.398 m | 0 |

Missed or swapped keypoints are not modelled.

**LLM planner through mission_ctrl** (mock provider): 20/20 valid proposals accepted; 25/25 hostile
ones rejected. The hostile set includes actuator fields, contradictions, injection text, bad schema
versions and NaN targets.

**mission_ctrl in closed loop** on the exact CW dynamics, 200 random starts within 20 m, DOCK goal,
commands in newtons (0.1 N per unit on 1 kg):

| Pilot | Docked | Collisions | Timeouts | mission_ctrl actions per flight |
|---|---|---|---|---|
| glideslope | 200/200 (107 steps mean) | 0 | 0 | 0 |
| direct (full thrust at the target) | 0 | 0 | 200 | 104 |

mission_ctrl has no backup controller: it stops the direct law from ever colliding, but it does not
fly it in to dock. That is the v2 filter's job in the Python stack.

**Curriculum:** a perfect outcome stream advances stage 1 to 2 in exactly 50 episodes; a poor one
rolls stage 2 back to 1.

**Integrator check**, 20 glideslope runs replayed with identical commands:

| Reference | Max position difference from the environment |
|---|---|
| RK4 at 10 ms | 4.5e-11 m |
| semi-implicit Euler at 0.1 s, a typical physics-engine step | 2.5 cm |

The Gazebo plugin uses the exact transition matrix, so it matches the first row, not the second.

## Browser simulator parity

`node spaceforge_mvp/viz/lab/sim.test.js`: 1063/1063 checks pass. [design.md](design.md#browser-simulator)
lists what they cover.

## Tests

| Suite | Command | Result |
|---|---|---|
| Python | `python3 -m pytest -q` | 260 passed, 12 skipped in base environment, 272 passed with optional adapters |
| Affected offline ROS packages | rl_env, mission_ctrl, observability | 101 passed |
| Earlier ROS packages without ROS | see the `python` job in `.github/workflows/ci.yml` | 217 passed, 1 skipped (live Gemini call, needs a key) |
| Earlier ROS workspace | `docker/ros.sh test` (Ubuntu 22.04 + Humble + Harmonic, same as the `ros` CI job) | 227 tests, 0 failures, 3 skipped |

The ROS run includes two live Gazebo tests. `test_sim_bridge_integration` checks `/clock`, fuel,
the command response and the 0.5 s command timeout. `test_gazebo_docking` flies the closed loop
(Gazebo, bridge, glideslope guidance, `mission_ctrl` with a DOCK goal, perception on the camera):
the chaser starts 20 m out and must dock with no fast pass through the capture sphere, and
perception must report a pose from the rendered image.

## Gazebo docking

`docker/ros.sh dock`, watched through the bridge (`--ros`):

| Measure | Value |
|---|---|
| Start | 20 m out on R-bar, at rest |
| Closing speed crossing 5 m | about 0.18 m/s (limit 0.2) |
| Docked | after 111 s of simulation time, at 0.499 m and 0.017 m/s |

## Not tested

- The PPO policy in Gazebo
- Perception feeding the guidance (it reports, nothing steers on it)
- Hardware of any kind

## Regenerating artifacts

| Artifact | Command |
|---|---|
| `checkpoints/ppo_spacecraft_final.zip` | `python3 -m spaceforge_mvp.training.train --total_timesteps 300000 --save_freq 50000 --seed 1`, then keep the snapshot with the best success on seeds 1000-1099 |
| `spaceforge_mvp/viz/scenarios/*.json` | `python3 -m spaceforge_mvp.viz.scenarios` |
| `spaceforge_mvp/viz/lab/policy.js`, `fixtures.json` | `python3 -m spaceforge_mvp.viz.lab_export` |
| `spaceforge_mvp/viz/dashboard.html` | `python3 -m spaceforge_mvp.viz.dashboard` |
| `spaceforge_mvp/viz/videos/*.mp4` (not committed) | `python3 -m spaceforge_mvp.viz.make_videos --film` |
