# Usage

All commands run from the repository root. [guide.md](guide.md) explains what each part does and
walks through operating it.

## Install

Python 3.10-3.12. Install CPU torch first; the default Linux wheel pulls in several GB of CUDA
libraries that this project does not use.

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install torch --index-url https://download.pytorch.org/whl/cpu
pip install -r requirements.txt
pip install -e .
pytest -q
```

On Python 3.13 the pinned numpy 1.26.4 has no wheel. Use
`pip install gymnasium==1.3.0 stable-baselines3==2.9.0 numpy "matplotlib>=3.8" pytest pillow`
instead of the requirements file.

## Run a mission

Every mission value is a required flag. Positions and velocities are in the Hill frame; the
simulator subtracts the target state to get the relative one.

```bash
python3 -m spaceforge_mvp.simulate \
  --controller glideslope \
  --start-pos 12 -7 3.5 --target-pos 2 1 0 \
  --start-vel 0 0 0 --target-vel 0 0 0 \
  --fuel 0.8 --duration 120 --dt 1 --mean-motion 0.00113 \
  --safety v2 --seed 42 --output-dir runs/demo
```

| Flag | Values |
|---|---|
| `--controller` | `glideslope`, `rl` (needs `--checkpoint checkpoints/ppo_spacecraft_final.zip`), `hot` (direct thrust at the target, for testing the filters) |
| `--safety` | `off`, `v1`, `v2` |
| `--max-accel` | actuator authority in m/s² per unit command, default 0.1 |
| `--nondeterministic` | sample PPO actions instead of using the mean |

The run writes three files to `--output-dir`:

| File | Contents |
|---|---|
| `mission.json` | the resolved inputs |
| `telemetry.json` | one frame per step: `t`, `pos`, `vel`, `cmd`, `applied`, `executed`, `override`, `dist`, `speed`, `fuel`, `dv` |
| `metrics.json` | `success`, `steps`, `start_dist`, `end_dist`, `end_speed`, `fuel_used`, `dv`, `overrides`, `terminal_reason` |

## Train and evaluate

```bash
python3 -m spaceforge_mvp.training.train --total_timesteps 500                  # smoke test
python3 -m spaceforge_mvp.training.train --total_timesteps 300000 --save_freq 50000 --seed 1
python3 -m spaceforge_mvp.eval.run_eval --checkpoint checkpoints/ppo_spacecraft_final.zip --episodes 50
```

Checkpoints go to `runs/ppo/`. A second run into the same directory stops rather than overwrite it;
pass `--save_dir runs/<new>` or `--allow-overwrite`. Training is unstable from snapshot to snapshot,
so evaluate every saved snapshot on held-out seeds and keep the best, rather than taking the last
one.

The validation matrix runs either controller on the observed state under nominal, randomized and
fault conditions:

```bash
python3 -m spaceforge_mvp.eval.validation_matrix --episodes 120 --seed 0                     # glideslope
python3 -m spaceforge_mvp.eval.validation_matrix --episodes 120 --seed 0 --controller ppo    # shipped PPO
```

## Mission Studio

The local server uses SQLite. To add the four official examples, run
`python3 -m spaceforge_mvp.product.manage seed` from the same directory and environment.
Use [Explore and account management](marketplace.md) for verification, exports and deletion.
For PostgreSQL, Redis, MinIO and worker setup follow [the deployment guide](deployment.md).

```bash
python3 -m spaceforge_mvp.web.server --port 8000
```

Open [127.0.0.1:8000](http://127.0.0.1:8000). Choose a quick start or describe a flight, then
select **Build mission**. Review the goal, design and hazards, select **Preview mission**, then
**Start training**. Use **View report** for saved highlights and retraining. **Saved runs**
contains pilots, replays and partial runs.

Without a key this is fully local. Optional `CMD_API_KEY` and `CMD_MODEL` are read from the
environment or the repository's ignored `.env`. The only remote parser is CommandCode, with
`deepseek/deepseek-v4-flash` as the default model. A failed request falls back to the local parser.
To force offline operation even if `.env` contains a key, start with
`CMD_API_KEY='' python3 -m spaceforge_mvp.web.server --port 8000`.

Set `MISSION_RUNS_DIR` to change the storage folder and `MISSION_TRAIN_PACE` to change the pause
between attempts (default 0.25 seconds). See the [Studio guide](mission_studio.md) for keyboard
controls, offline recording, the browser test and the [detector training guide](../spaceforge_mvp/mission/vision/README.md).

## Browser simulator

Open `spaceforge_mvp/viz/dashboard.html`. It is a bundled copy of `spaceforge_mvp/viz/lab/`. After
changing anything in `lab/`:

```bash
python3 -m spaceforge_mvp.viz.dashboard
```

After changing the physics, either filter or the checkpoint, regenerate the fixtures and weights
the page uses, then check the port:

```bash
python3 -m spaceforge_mvp.viz.lab_export
node spaceforge_mvp/viz/lab/sim.test.js
```

While working on the page, serve the repository (`python3 -m http.server 8000`) and open
`http://localhost:8000/spaceforge_mvp/viz/lab/index.html`, which loads the unbundled files.

**Keys:**

| Key | Action |
|---|---|
| `1` `2` `3` | Fly, Compare, Monte Carlo |
| `space` | play or pause |
| `.` | one step |
| `R` | reset |
| `←` `→` | scrub (`shift` for 10 steps) |
| `V` | next view |
| `F` | fit the view |
| `W/S`, `A/D`, `Q/E` | thrust along R-bar, V-bar, H-bar when you are flying |

URL parameters open a specific state, for example `dashboard.html#tab=compare&scenario=oblique`.

## Videos

Needs `ffmpeg` on the path.

```bash
python3 -m spaceforge_mvp.viz.make_videos 01_docking      # one clip, about 2.5 min
python3 -m spaceforge_mvp.viz.make_videos --film          # all clips plus a joined film, 6-9 min
python3 -m spaceforge_mvp.viz.preview docking 0 30 60     # single frames, for checking layout
```

The clips go to `spaceforge_mvp/viz/videos/` and are not committed. `--dpi` changes the resolution
(120 gives 1920×1080) and `--no-fades` drops the fades. The renderer prints nothing between its
start and finish lines; that is normal.

## ROS 2

With Docker, nothing else is needed:

```bash
docker build -f docker/ros.Dockerfile -t spaceforge-ros .
docker/ros.sh test        # build and run every colcon test, live Gazebo included
docker/ros.sh dock        # closed-loop docking in Gazebo; the console can watch it on :8765
docker/ros.sh shell       # a shell with the workspace built and sourced
```

On a host instead, you need ROS 2 Humble and Gazebo Harmonic. The `ros` job in
`.github/workflows/ros.yml` is the reference setup.

```bash
sudo apt install ros-humble-vision-msgs libegl1 libgl1-mesa-dri   # perception; off-screen camera rendering
pip install -r requirements.txt pyyaml optuna opencv-python-headless==4.10.0.84 && pip install -e .
pip install setuptools==58.2.0          # newer setuptools breaks ament_python builds on Humble
source /opt/ros/humble/setup.bash
colcon build --cmake-args -DBUILD_TESTING=ON
source install/setup.bash
colcon test && colcon test-result --verbose
```

Run the closed-loop docking (Gazebo, bridge, glideslope guidance, mission_ctrl with a DOCK goal,
perception on the camera). `rate:=50` runs five times faster than real time; drop `headless:=true`
for the Gazebo GUI:

```bash
ros2 launch spaceforge_gazebo docking.launch.py headless:=true rate:=50
ros2 topic echo /spaceforge/mission/override_events      # what mission_ctrl changed, and why
ros2 topic echo /spaceforge/perception/target_pose       # pose from the camera
```

Training on the ROS-side environment, and curriculum or hyperparameter search driving it:

```bash
ros2 run spaceforge_rl_trainer spaceforge-rl-train --config ros2_ws/src/spaceforge_rl_trainer/config/stage1_ppo.yaml
ros2 run spaceforge_auto_trainer spaceforge-auto-train hpo --trials 10 --timesteps 20000 --output-dir runs/hpo
ros2 run spaceforge_auto_trainer spaceforge-auto-train curriculum --rounds 5 --timesteps 50000 --output-dir runs/curriculum
```

Each package's README covers its own interface.

## Troubleshooting

| Problem | Fix |
|---|---|
| `ModuleNotFoundError: spaceforge_mvp` | run `pip install -e .`, or prefix commands with `PYTHONPATH=.` |
| `pip install -r requirements.txt` tries to build numpy | you are on Python 3.13; see Install |
| torch download is several GB | install it from the CPU index first |
| `ffmpeg not found on PATH` | `sudo apt install ffmpeg` |
| the page changed nothing after an edit to `lab/` | rebuild `dashboard.html` |
| `<frozen runpy>` RuntimeWarning from `train` or `run_eval` | harmless |
| `FileExistsError` from `train` | the save directory already holds a run; use a new `--save_dir` or `--allow-overwrite` |
| no camera image in Gazebo headless | install Mesa EGL (`libegl1 libgl1-mesa-dri`); headless runs render off-screen |

## Mission analysis and verification

See [model selection, evidence and operating limits](verification_evidence.md) for the seven engineering tools, Earth profile 2, DOP853 and uncertainty sampling.

Open **Analysis** in Studio to create a separate 3D study or carry selected settings over from Customize. Start with a short orbit and choose **Run high-fidelity analysis**. Results include downloadable telemetry, evidence and a hash manifest. See [models and limits](analysis_core.md), [V&V and uncertainty](validation.md), [interchange and SIL](sil_hil.md), [standards](standards_mapping.md) and [operations](deployment.md#analysis-worker).

```bash
mkdir -p runs
python3 -m spaceforge_mvp.analysis --validate > runs/checks.json
python3 -m spaceforge_mvp.analysis --evidence-pack runs/verification-evidence.zip
python3 -m spaceforge_mvp.analysis --config examples/analysis.json --out runs/first-analysis
```

To prepare an independent full-force comparison, run `python3 -m spaceforge_mvp.analysis --full-force-plan examples/full_force.json > runs/plan.json`, execute the external tool, assemble the reviewed result with `python3 examples/assemble_full_force_fixture.py runs/plan.json runs/external-result.json --out runs/full_force.json`, then verify with `--full-force-verify fixture.json --sha256 <digest>`. The assembly script validates the plan and schema but never generates or verifies the external state itself. See [validation](validation.md#independent-full-force-fixture) for the schema and review steps.

For browser verification use the [Studio browser setup](mission_studio.md#development-checks) with the server on port 8000 and run `node spaceforge_mvp/tests/analysis_smoke.cjs`. Use an isolated test workspace. The test submits a small job, downloads its artifacts and saves screenshots under runs/analysis-browser.

### HTTP contract

All routes start with /api/analysis. Run requests are flat version-1 JSON objects. See [a sample campaign](../examples/analysis.json) and [a body-mounted finite burn](../examples/finite_burn.json). Unknown fields are rejected. Use a verified same-origin session or a valid Studio bearer credential in cloud mode. Treat local guest evidence as shared.

| Method and path | Result |
|---|---|
| GET /config | Defaults, vehicle presets, missions and uncertainty names |
| GET /validation | Measured checks, counts, sources, capability matrix, open gaps and version hash |
| GET /capabilities | Static capability matrix, verification status, limitations and standards crosswalk |
| GET /design | First-order design calculator catalog, equations, assumptions and sources |
| POST /design/{tool} | Evaluate a design aid such as `j2_rates`, `eclipse_fraction`, `hohmann`, `lambert`, `lambert_multirev`, `lambert_transfer_scan`, `link_budget` or `fspl` |
| GET /trajectory | Bounded finite-burn duration optimizer contract and assumptions |
| POST /trajectory/finite-burn | Bisection search for a velocity-aligned two-body finite burn matching an ideal delta-v energy target |
| POST /trajectory/apoapsis | Bisection search for a two-body finite burn targeting an elliptic apoapsis altitude with Hohmann reference |
| GET /hil | Deterministic message-adapter loopback harness contract and registered adapters |
| POST /hil/run | Run a bounded virtual-clock command-link fault-injection study (loss, duplicate, corrupt, delay, jitter, watchdog) |
| GET /ground | Ground-station pass and contact planner contract, assumptions and request fields |
| POST /ground/passes | Propagate a bounded mission Config and return sampled station passes |
| POST /ground/contacts | Combine station passes with free-space link budgets (C/N0, Eb/N0, margin) and estimated data volume |
| POST /ground/network | Multi-station contact allocation (1–16 stations) with priority/data-volume/earliest scheduling, handover gaps, overlap and coverage-union metrics |
| GET /estimation | Attitude MEKF and orbit EKF contract, limits and assumptions |
| POST /estimation/{attitude\|orbit} | Run a bounded deterministic truth-vs-filter experiment with residuals, covariance and optional dropouts |
| GET /trajectory | Finite-burn optimizer contract, limits and assumptions |
| POST /trajectory/finite-burn | Optimize one velocity-aligned finite burn for a two-body equivalent delta-v target |
| GET /hil | Message-adapter contract, fault-injection assumptions and adapter profiles |
| POST /hil/run | Run a bounded deterministic loopback adapter/fault-injection drill |
| GET /evidence | Verification evidence ZIP with hashes, capability matrix, open gaps and optional Ed25519 signature |
| POST /runs | 202 and id. Set mission to sil for the internal reference controller. |
| POST /montecarlo | Same contract with samples greater than zero |
| GET /runs/{id} or /montecarlo/{id} | queued, running, complete, cancelled or error, progress percentage and final summary |
| POST /runs/{id}/cancel | Request cancellation. Poll until terminal. |
| GET /runs/{id}/report?format=json | Full evidence with history, trials and verification. Other formats are html and optional pdf. |
| GET /runs/{id}/certificate | JSON artifact checksums and decision limits |
| GET /runs/{id}/export?format=csv | Telemetry. Also accepts config, events and oem. |
| WebSocket /sil | Local attitude bench protocol described in the SIL guide |

Owner mismatch returns 404. Incomplete artifacts return 409, invalid configuration 422 and capacity or rate exhaustion 429. An omitted optional format returns 404. In local guest mode a complete example submission is

```bash
curl -fsS http://127.0.0.1:8000/api/analysis/runs \
  -H 'Content-Type: application/json' --data-binary @examples/analysis.json
```

## Enterprise verification

Install the optional packages in the Python 3.12 environment. The enterprise flag is off by default. For a private first run, including a separate database and operator outbox, use the [workspace walkthrough](enterprise.md#start-a-private-evaluation).

```bash
python3 -m pip install -e '.[analysis,enterprise]'
SPACEFORGE_ENTERPRISE=1 CMD_API_KEY='' python3 -m spaceforge_mvp.web.server --port 8000
```

Open **Verification workspaces** and follow the [scenario and criteria example](traceability.md). For a hosted evaluation set SPACEFORGE_ENTERPRISE=1 before [Compose startup](deployment.md#enterprise-services). For a customer network, use the [Helm and offline-image guide](onprem.md). Keep production identities, transaction data and mission files out of test environments.

### Offline regression checks

Prepare the [browser tools](mission_studio.md#development-checks) before disconnecting. Run the following from the repository root with ports 18181 and 18183 available. Browser tests use dedicated temporary accounts and storage. The regression runner exits unsuccessfully if a scenario fails. Its timestamps and measured runtime vary.

```bash
mkdir -p runs
export CMD_API_KEY='' NODE_PATH="$PWD/runs/studio-tools/node_modules"
python3 -m pytest -q
node spaceforge_mvp/viz/lab/sim.test.js
find spaceforge_mvp -type f \( -name '*.js' -o -name '*.cjs' \) -print0 | xargs -0 -n1 node --check
python3 -m examples.verification_suite > runs/regression.json
python3 -m examples.flight_adapter
node spaceforge_mvp/tests/enterprise_smoke.cjs
node spaceforge_mvp/tests/product_smoke.cjs
```

Against a fresh local server on port 8000 run `node spaceforge_mvp/tests/analysis_smoke.cjs` and `node spaceforge_mvp/tests/studio_smoke.cjs`. Keep the default training pace so the browser can observe live episodes. See [evidence collection](compliance_mapping.md) for inventory, scan and recovery steps.

## Verification Workspace checks

Decision support only. Not flight certification.

Follow the [local workspace setup](enterprise.md) and [first study](traceability.md). The verification workspace uses the existing Studio account. For the browser checks, use a local Playwright installation with matching Chromium. Both commands start an isolated SQLite server on port 18183 and save screenshots and test packages under a private directory in runs. Keep the database, mail outbox and keys private.

```bash
python3 -m pytest -q
python3 -m pytest -q spaceforge_mvp/tests/test_enterprise.py
python3 -m spaceforge_mvp.analysis --validate
python3 -m examples.verification_suite
node --check spaceforge_mvp/web/static/enterprise.js
node --check spaceforge_mvp/tests/enterprise_smoke.cjs
NODE_PATH="$PWD/runs/studio-tools/node_modules" node spaceforge_mvp/tests/enterprise_smoke.cjs
SMOKE_SIGNED=1 NODE_PATH="$PWD/runs/studio-tools/node_modules" node spaceforge_mvp/tests/enterprise_smoke.cjs
```

The Python 3.12 default environment recorded 260 passed and 12 skipped, including 22 passed and 3 skipped in the enterprise suite. The missing integrations were MFA, federation, SGP4, CSPICE, external atmosphere and ERFA. With optional dependencies enabled all 272 passed. The six offline scenarios reported success. Analysis validation recorded 95 PASS, 0 FAIL and 2 SKIPPED. Spacecraft hardware correlation and independent review of the Orekit comparison are open. See the [evidence report](verification_evidence.md).

For the [offline encounter workflow](mission_studio.md#from-a-prompt-to-a-controlled-experiment), start an isolated Studio server on port 18184 and run `NODE_PATH="$PWD/runs/studio-tools/node_modules" node spaceforge_mvp/tests/encounter_smoke.cjs`. This test creates a training session. It covers the Apophis dialog, local parsing, reference screening, 3D study export and a fixed-pilot report. The 30-second engineering run is a handoff test and misses its orbit target.
