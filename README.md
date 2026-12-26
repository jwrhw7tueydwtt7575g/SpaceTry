# SpaceForge

Design a simulated space mission from a short prompt, watch a pilot train, and inspect the flight report. SpaceForge also includes a Python docking simulator, a browser lab, mission analysis tools and an optional verification workbench.

[![Python tests](https://github.com/jwrhw7tueydwtt7575g/SpaceTry/actions/workflows/ci.yml/badge.svg)](https://github.com/jwrhw7tueydwtt7575g/SpaceTry/actions/workflows/ci.yml)
[![Frontend checks](https://github.com/jwrhw7tueydwtt7575g/SpaceTry/actions/workflows/frontend.yml/badge.svg)](https://github.com/jwrhw7tueydwtt7575g/SpaceTry/actions/workflows/frontend.yml)
[![Lint](https://github.com/jwrhw7tueydwtt7575g/SpaceTry/actions/workflows/lint.yml/badge.svg)](https://github.com/jwrhw7tueydwtt7575g/SpaceTry/actions/workflows/lint.yml)

[Quick start](#quick-start) · [Benchmarks](#benchmarks) · [Verification workspaces](#verification-workspaces) · [Guide](docs/guide.md)

## Mission Studio

> Dock a white rocket with a space station above Earth.

[![Animated highlights of the actual mission setup, live training, docking and report](docs/images/mission-studio.gif)](docs/media/mission-studio.mp4)

**[Watch the full recording (2 min 8 s)](docs/media/mission-studio.mp4)** · [Approach too fast](docs/media/fast-approach.mp4) · [Successful docking](docs/media/docking.mp4) · [Vision overlay](docs/images/studio.jpg)

The recording uses the offline parser, the white Alba design and 36 training attempts. The pilot tries 12 sets of guidance parameters per round. The top two scores guide the next round through the cross-entropy method (CEM). The animated preview condenses the full recording.

After [installing the Python dependencies](docs/usage.md#install), run

```bash
python3 -m spaceforge_mvp.web.server --port 8000
```

Open [Mission Studio](http://127.0.0.1:8000). The local parser works without a key. To use
CommandCode, set `CMD_API_KEY` in the git-ignored `.env`. The renderer, simulation, CPU vision
model and video encoder all run locally.

Open **Explore** to fly fixed challenges, earn verified scores or browse creator releases.
[Physics validation](docs/physics_validation.md) explains the 24 analytical checks and the
limits of the model. For the optional hosted sandbox, see [deployment](docs/deployment.md),
[the marketplace guide](docs/marketplace.md) and [pricing assumptions](docs/business_model.md).
Checkout supports test transactions only.

- Launch from Earth, enter orbit, land on a pad or rendezvous with a station. Set the target,
  fuel, payload, asteroid fields and timed failures before committing to a flight.
- Compare four attempts, inspect the tanks in cutaway, or switch on the vision overlay.
  Record the 3D view as WebM or download a flight map for any saved attempt.
- Inspect learning curves, failure causes and automatic highlights. Apply an improvement and
  retrain to compare against the original. **Saved runs** reopens reports and pilots.

The [Studio guide](docs/mission_studio.md) covers the controls, training method, limitations,
saved files and browser checks. The original docking simulator and ROS 2 workflows remain separate.

## Mission analysis and verification

Open **Analysis** for a separate 3D flight study with rigid-body attitude, configurable perturbations, power and temperature, event telemetry and seeded Monte Carlo trials. Inspect reference errors and download the report, OEM and integrity manifest. **Analysis evidence only. Not flight certification.** The planar trainer and legacy docking simulator remain separate.

[Model assumptions](docs/analysis_core.md) · [API and commands](docs/usage.md#mission-analysis-and-verification) · [Validation results](docs/validation.md) · [Aerospace curriculum review](docs/aerospace_curriculum_review.md) · [Verification roadmap](docs/aerospace_verification_roadmap.md) · [SIL and orbit exchange](docs/sil_hil.md) · [Standards mapping](docs/standards_mapping.md)

## Verification workspaces

Enable the optional workbench with `SPACEFORGE_ENTERPRISE=1`. Open **Verification workspaces** in Studio to link versioned requirements to flight simulations, compare campaigns, exercise the local attitude controller and export evidence for reviewers. The workbench uses verified accounts and keeps personal flights and marketplace privileges separate.

[First workspace](docs/enterprise.md) · [Requirements and gates](docs/traceability.md) · [Identity and signing](docs/security.md) · [Trust Center](docs/trust_center.md) · [Control evidence](docs/compliance_mapping.md) · [Private deployment](docs/onprem.md)

The workbench produces simulation evidence. Independent assessment is required for flight use, security assurance and regulatory decisions.

### A battery reserve test

A simulated CubeSat starts with 32 Wh and receives no solar power for 20 minutes. At 30 W the battery falls to 22 Wh, below the 25 Wh requirement. Reducing the load to 12 W leaves 28 Wh. The recording shows how a scenario change marks the old result stale, then follows the new run through evidence verification.

[![Kite-1 test, failed baseline, revised scenario and verified evidence](docs/images/kite-power.gif)](docs/media/kite-power.mp4)

[Watch the workbench recording (1 min 19 s)](docs/media/kite-power.mp4) · [Read the one-page case study](docs/media/kite-power.pdf)

## Benchmarks

| Study | Observed result | Evidence |
|---|---|---|
| Studio docking, seed 7 | 24 of 36 docked. Successes by round were 2, 10 and 12 out of 12. Best flight was attempt 17. | [All attempts](docs/benchmarks/docking.csv) |
| Orbit propagation | 5,400 simulated seconds in 0.3696 s median, with 206 accepted steps and 55 rejected | [Benchmark script](examples/benchmark_analysis.py) |
| Analysis validation | 95 passed, 0 failed, 2 skipped | [Measured values and tolerances](docs/benchmarks/validation.json) |
| Orbital cross-check | 36 Orekit epoch comparisons across three regimes, independent review pending | [Reference cases and residuals](examples/external_vv/README.md) |
| Magnetic environment | 1,365 GOES-19 samples, 19.79 nT RMS residual | [Measured comparison and limits](docs/verification_evidence.md) |
| Vision detector | 0.7376 mAP at IoU 0.50 on 360 held-out synthetic WebGL frames | [Per-class metrics](spaceforge_mvp/mission/vision/models/model_card.json) |
| Regression scenarios | All six succeeded across orbit, transfer, descent, docking, attitude control and validation | [Scenario runner](examples/verification_suite.py) |
| JavaScript parity | 1,063 checks passed, including 12 complete episodes | [Parity tests](spaceforge_mvp/viz/lab/sim.test.js) |

Training attempts share one seeded scenario. Their success rate describes this run only. The detector was evaluated on synthetic scenes. Vehicle hardware correlation and independent acceptance of the full-force candidate remain open. Decision support only. Not flight certification. See [validation limits](docs/validation.md) and [controller benchmarks](docs/results.md).

The timing above is a local measurement with Python 3.12.3 and NumPy 1.26.4, using five timed runs after one warm-up. Host load affects timing. Run these checks from the repository root after installation.

```bash
python3 -m examples.benchmark_analysis
python3 -m examples.verification_suite
python3 -m spaceforge_mvp.analysis --validate
node spaceforge_mvp/viz/lab/sim.test.js
```

## Quick start

![Docking simulator](docs/images/lab-fly.png)

Open [`spaceforge_mvp/viz/dashboard.html`](spaceforge_mvp/viz/dashboard.html) in a browser. It is
a single file with no server and no dependencies. It runs the simulator, both safety filters and the
trained PPO network in the page:

- **Fly**: pick a controller and a safety filter, start, and toggle faults while it flies. Keys
  `W/S`, `A/D`, `Q/E` steer when you are the pilot.
- **Compare**: one start flown with no filter, the v1 veto and the v2 filter side by side.
- **Monte Carlo**: many random starts per filter; click a point to fly that start.

The page runs a JavaScript port of the Python simulator. `node spaceforge_mvp/viz/lab/sim.test.js`
checks it against fixtures generated from Python (1063 checks, including 12 full episodes matched
step by step), and CI runs that check.

To run the Python side:

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install torch --index-url https://download.pytorch.org/whl/cpu
pip install -r requirements.txt && pip install -e .
pytest -q

python3 -m spaceforge_mvp.simulate --controller glideslope --safety v2 \
  --start-pos 12 -7 3.5 --target-pos 0 0 0 --start-vel 0 0 0 --target-vel 0 0 0 \
  --fuel 1.0 --duration 300 --dt 1 --mean-motion 0.00113 --seed 42 --output-dir runs/demo
```

[docs/usage.md](docs/usage.md) covers every command, the videos and troubleshooting.

## Results

The standalone docking simulator starts a chaser up to 20 m from its target. Docking requires a range of at most 0.5 m and a speed below 0.1 m/s. It propagates the Clohessy–Wiltshire equations with their exact state transition matrix. The optional safety filter can override unsafe thrust commands. These experiments use the standalone controllers, including the shipped PPO policy.

500 random starts within 20 m, default settings (0.1 m/s² per unit command, 1 s step):

| Controller | Filter | Docked | Collisions | Fastest entry into the 5 m keep-out zone |
|---|---|---|---|---|
| Glideslope | any | 500/500 | 0 | 0.175 m/s |
| PPO (shipped checkpoint) | off or v1 | 500/500 | 0 | 0.958 m/s |
| PPO (shipped checkpoint) | v2 | 500/500 | 0 | 0.194 m/s, 10.8 takeovers per flight |

The PPO policy docks every time, but on its own it enters the keep-out zone at almost five times
the 0.2 m/s limit. With v2 in the loop it stays under the limit.

The direct law, 250 starts within 6 m (Monte Carlo tab of the
browser simulator):

| Filter | Docked | Collisions |
|---|---|---|
| off | 0 | 247 |
| v1 (veto) | 0 | 137 |
| v2 | 250 | 0 |

The PPO policy is slower than the glideslope (206 vs 107 steps) and uses more fuel (0.024 vs 0.014
of the tank). Its training is unstable: held-out success across snapshots of one run went 100, 58,
31, 1, 86, 98%. Full numbers and how to reproduce them: [docs/results.md](docs/results.md).

## How the safety filter works

- **v1** rejects any command inside 5 m that does not lower the speed while the vehicle is moving
  faster than 0.2 m/s. A rejected command is zeroed, so the vehicle coasts. Coasting is not
  braking, which is why v1 still lets the direct law hit the target.
- **v2** predicts each step under the controller's command and checks it against a closing-speed
  limit. Outside 5 m the limit is a braking curve that ends at 0.2 m/s at the keep-out boundary.
  Inside 5 m it tapers to 0.05 m/s. If the step would break the limit, the glideslope flies that
  step instead; if the glideslope would also break it, a brake sized to the excess speed does.
  This is the Simplex pattern: an unverified controller flies until a simple, well-understood one
  has to take over.

[docs/design.md](docs/design.md) has the dynamics, environment, reward and filter in detail.

## Repository layout

```
spaceforge_mvp/
  core/cw_dynamics.py       exact CW propagation
  env/spacecraft_env.py     Gymnasium environment (10-D observation, 3-D thrust command)
  safety/mission_safety.py  v1 interlock and the shared speed envelope
  control/glideslope.py     glideslope guidance and the direct test law
  control/rta.py            v2 runtime-assurance filter
  training/, eval/          PPO training, evaluation, validation matrix
  simulate.py               command-line mission runner
  viz/lab/                  browser simulator sources; dashboard.py bundles them
  viz/render.py             MP4 renderer
checkpoints/                shipped PPO policy and how it was selected
ros2_ws/                    ROS 2 Humble / Gazebo Harmonic packages
docker/                     ROS 2 + Gazebo image and a run script (test, dock, shell)
docs/                       guide, design, results, usage, project report
```

## ROS 2 and Gazebo

`ros2_ws/` holds eight packages:

| Package | Contents |
|---|---|
| `spaceforge_gazebo` | Gazebo plugin propagating the same CW dynamics, and the ROS bridge |
| `spaceforge_rl_env` | the environment over ROS transport |
| `spaceforge_rl_trainer` | PPO training against it |
| `spaceforge_mission_ctrl` | goal validation and thrust limits, independent of whoever proposes goals |
| `spaceforge_llm_planner` | an LLM that may only propose goals to `mission_ctrl` |
| `spaceforge_perception` | target pose from keypoints with solvePnP |
| `spaceforge_auto_trainer` | Optuna search and a training curriculum |
| `spaceforge_observability` | telemetry bridge, replay and a browser console |

They build, and their 227 tests pass in a Humble + Harmonic container that matches the `ros` CI
job. Two of them run live Gazebo: one checks the bridge (clock, fuel, command timeout), and one
flies the whole loop: the chaser starts 20 m out and docks through `mission_ctrl`, with
perception reporting the target pose from the rendered camera.

`docker build -f docker/ros.Dockerfile -t spaceforge-ros .` then `docker/ros.sh test` runs that
suite, and `docker/ros.sh dock` flies the docking with the mission console attached
([guide, section 4.5](docs/guide.md#45-ros-2-and-gazebo)).

## Known gaps

- The ROS mission controller has no backup controller: it prevents collisions but cannot fly a bad
  pilot in to dock, as the Python v2 filter can.
- The PPO policy was trained only without randomization or faults (it still docks under both; see
  results), and has not been flown in Gazebo.
- Perception reports the target pose but does not feed the guidance yet.
- The browser simulator matches Python exactly only for noise-free runs; random draws use a
  different generator.

## License

MIT. See [LICENSE](LICENSE).
