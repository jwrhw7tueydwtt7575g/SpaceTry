# SpaceForge: what it is, how it works, how to run it

This guide is the long version. It explains what the project does and why, the ideas it rests on,
how the parts fit together, and how to operate each of them. The other documents go deeper on one
topic each:

| Document | Read it for |
|---|---|
| [README](../README.md) | the two-minute summary |
| [design.md](design.md) | the exact dynamics, reward, controller and filter equations |
| [results.md](results.md) | every measured number and the command that reproduces it |
| [usage.md](usage.md) | the command reference and troubleshooting table |
| [report.md](report.md) | the project write-up with references |
| `ros2_ws/src/*/README.md`, `*_CONTRACT.md` | the interface of each ROS package |

Contents:

1. [What it does](#1-what-it-does)
2. [Concepts](#2-concepts)
3. [Architecture](#3-architecture)
4. [Operating it](#4-operating-it)
5. [Reading the outputs](#5-reading-the-outputs)
6. [What has been verified, and what has not](#6-what-has-been-verified-and-what-has-not)
7. [Extending it](#7-extending-it)
8. [Glossary](#8-glossary)

---

## 1. What it does

### The problem

Two spacecraft in the same orbit: a **target** (a station, a satellite) and a **chaser** that has to
come alongside and touch it gently. In this project "docked" means the chaser is within **0.5 m** of
the target and moving slower than **0.1 m/s**. Arrive faster and it is a collision; run out of fuel
or time and the mission fails.

This is hard for three reasons:

1. **Orbital mechanics is not intuitive.** Pointing at the target and thrusting does not fly a
   straight line. Relative motion in orbit is coupled: drift sideways along the orbit and you start
   to move up or down; move up and you drift backwards.
2. **Thrust is weak.** The chaser can change its speed by at most 0.1 m/s every second. If it is
   going fast near the target, it may not be able to stop in time.
3. **The pilot may not be trustworthy.** The interesting pilots are learned (a neural network
   trained by reinforcement learning) or generated (an LLM proposing goals). Neither comes with a
   proof that it will not hit the target.

### The idea

Put a small, simple, checkable **safety filter** between whatever is flying and the thrusters. The
pilot proposes a command every step. The filter predicts where that command leads. If the
prediction stays inside a safe speed envelope, the command goes through untouched. If not, a simple
controller whose behaviour is known flies that step instead, or the filter brakes.

This is the **Simplex** pattern from safety-critical control: let a high-performance, unverified
controller fly, and switch to a verified one only at the moment it would do something unsafe. It
lets you use a learned policy without trusting it.

### What you get

| Piece | What it is | Where |
|---|---|---|
| Simulator | exact relative orbital dynamics (Clohessy-Wiltshire), faults, sensor noise, fuel | `spaceforge_mvp/core`, `env` |
| Pilots | glideslope guidance law, a trained PPO policy, a deliberately bad "direct" law, a person on the keyboard | `spaceforge_mvp/control`, `checkpoints/` |
| Safety filters | v1 (a veto) and v2 (runtime assurance with a backup controller) | `spaceforge_mvp/safety`, `control/rta.py` |
| Evaluation | Monte Carlo runs, a validation matrix under noise and faults, training | `spaceforge_mvp/eval`, `training` |
| Browser simulator | the whole thing in one HTML file, no install | `spaceforge_mvp/viz/dashboard.html` |
| ROS 2 + Gazebo stack | the same physics in Gazebo, a ROS safety boundary (`mission_ctrl`), camera-based perception, an LLM planner, RL training and curriculum | `ros2_ws/src/` |
| Observability | a telemetry bridge and a browser mission console for live runs and recordings | `ros2_ws/src/spaceforge_observability` |

### What it is not

It is a research and teaching testbed. It is not flight software, it has never touched hardware,
the chaser is a point mass (no attitude control), and the safety argument is tested, not formally
proved. Section 6 lists exactly what has and has not been checked.

---

## 2. Concepts

You can use the browser simulator without any of this. Read it before changing the physics, the
filters or the training.

### 2.1 The frame: LVLH

Everything is measured **relative to the target**, in the target's local orbital frame (LVLH, also
called the Hill frame):

| Axis | Name | Points |
|---|---|---|
| x | **R-bar** (radial) | straight up, away from Earth |
| y | **V-bar** (along-track) | the direction the target is flying |
| z | **H-bar** (cross-track) | perpendicular to the orbit plane |

The target sits at the origin. A chaser at `(12, -7, 3.5)` m is 12 m above, 7 m behind and 3.5 m
to the side.

### 2.2 The physics: Clohessy-Wiltshire

For two objects close together in a circular orbit, relative motion follows the
**Clohessy-Wiltshire (CW)** equations:

```
ax =  3n²·x + 2n·vy + ux
ay = -2n·vx         + uy
az = -n²·z          + uz
```

`n` is the orbit's mean motion, 0.00113 rad/s here (a 92-minute low Earth orbit), and `u` is the
thrust acceleration. The `2n·vy` and `-2n·vx` terms are the coupling that makes orbital motion
unintuitive.

These equations have an exact solution. `core/cw_dynamics.py` steps the state forward with the
closed-form **state transition matrix**, holding the thrust constant over the step. There is no
numerical integrator, so there is no integration error: an independent RK4 at 10 ms agrees to
4.5e-11 m. The Gazebo plugin and the browser simulator use the same matrix.

### 2.3 Authority, commands and units

A pilot outputs a **normalized command**: three numbers in [-1, 1], one per axis. The **authority**
turns that into physics:

> **1 unit of command = 0.1 m/s² of acceleration = 0.1 N of force on the 1 kg chaser.**

That conversion is the same everywhere: the Python environment, the browser, the ROS packages
(which speak newtons) and the Gazebo plugin (which clamps to 0.1 m/s²). Mixing these up silently
changes the physics by a factor of ten, so it is pinned in one place (`spaceforge_mvp/config.py`)
and tested.

The authority matters a great deal. The first PPO policy was trained at 1 m/s² per unit and never
learned to dock: random exploration alone changed the speed by about 1 m/s per step, against a
docking limit of 0.1 m/s. At 0.1 m/s² the same settings train to 100%.

### 2.4 Fuel and Δv

**Δv** ("delta-v") is the total change in velocity the thrusters produced, in m/s; it is the
standard measure of how much a manoeuvre costs. The simulator also keeps a **fuel fraction** from
1.0 (full) to 0.0: each step burns `0.001 × (|ux| + |uy| + |uz|)` in normalized units, plus any
leak. A typical glideslope docking uses about 1.4% of the tank.

### 2.5 The keep-out sphere and the closing-speed envelope

**Range** is the distance to the target. **Closing speed** is how fast the range shrinks (positive
when approaching). The safety rules are about closing speed as a function of range:

- Inside the **5 m keep-out sphere**, closing speed should be under **0.2 m/s**.
- At the **0.5 m capture sphere**, total speed must be under **0.1 m/s** to count as docked.

The v2 filter turns this into a continuous limit, the **closing-speed envelope**:

```
r ≥ 5 m:  v_lim(r) = sqrt(0.2² + 2 · 0.5 · a_max · (r − 5))     a braking curve
r < 5 m:  v_lim(r) = clamp(0.2 · r / 5, 0.05, 0.2)              a taper to half the docking speed
```

The outer part is a **braking curve**: a chaser under it can always slow to 0.2 m/s by the time it
reaches 5 m using only half its thrust. Without it, a fast vehicle could arrive at the boundary
going too fast to stop. (This is not hypothetical: the PPO policy did exactly that, at 0.958 m/s,
before the braking curve was added.)

```mermaid
xychart-beta
    title "v2 closing-speed limit (a_max = 0.1 m/s²)"
    x-axis "range (m)" [0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20]
    y-axis "limit (m/s)" 0 --> 1.3
    line [0.05, 0.05, 0.08, 0.12, 0.16, 0.20, 0.37, 0.49, 0.58, 0.66, 0.73, 0.80, 0.86, 0.92, 0.97, 1.02, 1.07, 1.11, 1.16, 1.20, 1.24]
```

The Closing speed vs range chart in the browser simulator draws this curve in red, with the
flight's actual path over it.

### 2.6 The pilots

| Pilot | How it decides | Why it is here |
|---|---|---|
| **Glideslope** | Commands a velocity toward the target that shrinks with range (`min(0.5, d/30, 0.5·sqrt(2·a_max·d))`) and cancels the CW coupling with feed-forward. | A classical guidance law with known behaviour. It is also the v2 filter's backup. |
| **PPO** | A 64-64 neural network trained with Proximal Policy Optimization (Stable-Baselines3) on random starts within 20 m. Input: the 10-value observation. Output: the 3 commands. | The untrusted, learned pilot the filter exists for. |
| **Direct** ("hot" on the command line) | Full thrust straight at the target. Never brakes. | A worst case. Without a filter it always crashes. |
| **Manual** | You, on the keyboard (browser only). | Try to dock by hand and see why it is hard. |

The **observation** the PPO policy sees has 10 values: position / 20 m, velocity / 2 m/s, fuel
fraction, elapsed fraction of the episode, and a 2-D unit bearing to the target.

### 2.7 The safety filters

**v1, the veto** (`safety/mission_safety.py`). Inside 5 m and above 0.2 m/s, any command that does
not reduce speed is replaced by zero thrust; below 5% fuel, all thrust stops. The flaw: zero thrust
is not braking. A vehicle that is already fast coasts into the target. Against the direct law, v1
turns a 1.10 m/s crash into a 0.50 m/s crash.

**v2, runtime assurance** (`control/rta.py`). Every step:

```mermaid
flowchart TD
    A[Pilot command] --> B{Predict the step<br/>8 samples: under the envelope<br/>and slow enough at capture?}
    B -- yes --> P[Apply the pilot's command]
    B -- no --> C{Predict the glideslope's command<br/>instead: safe?}
    C -- yes --> G[Glideslope flies this step]
    C -- no --> K[Brake on the closing velocity,<br/>sized to the excess; never reverses,<br/>never adds sideways speed]
    F[Fuel below 5%] -.-> H[Hold, or brake if coasting<br/>would break the limit]
```

The pilot keeps control for as long as it behaves, and gets it back the next step. With the PPO
policy, v2 takes over about 11 times in a 190-step flight. With the direct law, it takes over almost
every step and docks it anyway.

### 2.8 Faults, noise and randomization

Real vehicles are not ideal. The simulator can inject:

| Fault | Effect |
|---|---|
| Stuck thruster | one axis held at a fixed command (+0.6 on V-bar in the browser) |
| Thrust bias | a constant offset added to the command |
| Command dropout | a fraction of steps get zero thrust |
| Sensor freeze | a fraction of readings repeat the previous one |
| Fuel leak | the tank drains continuously |

**Domain randomization** varies the vehicle instead: mass 0.8-1.2 kg, thruster effectiveness ±10%,
thrust noise, and noise on the position and velocity the pilot sees. The validation matrix runs
every pilot under nominal, randomized and fault conditions, flying on the noisy observed state, not
the true one.

### 2.9 The ROS side in one paragraph

ROS 2 is the middleware real robots use: independent programs (**nodes**) exchange typed messages
over named **topics**. Gazebo is a 3D robot simulator. The `ros2_ws/` workspace rebuilds the same
system as separate nodes, in physical units, so that the safety boundary, perception and planning
can be tested the way they would be deployed: as processes that can crash, lag or send garbage, and
that only see each other's messages. Its safety boundary, `mission_ctrl`, reuses the v2 envelope
from the Python core but has no backup pilot: it can stop or brake the vehicle, never steer it.

---

## 3. Architecture

### 3.1 The big picture

```mermaid
flowchart LR
    subgraph core["spaceforge_mvp (Python core)"]
        dyn["core/cw_dynamics<br/>exact CW step"]
        env["env/spacecraft_env<br/>Gymnasium env, faults,<br/>randomization, reward"]
        ctrl["control/<br/>glideslope, direct"]
        ppo["checkpoints/<br/>PPO policy"]
        filt["safety/ + control/rta<br/>v1 veto, v2 envelope"]
        evals["eval/, training/<br/>Monte Carlo, matrix, PPO"]
        ctrl --> filt
        ppo --> filt
        filt --> env
        dyn --> env
        env --> evals
    end
    core -- "lab_export: weights +<br/>1063 parity fixtures" --> lab["Browser simulator<br/>viz/lab → dashboard.html"]
    core -- "record: traces" --> traces[("scenario and<br/>telemetry JSON")]
    core -- "imported as a library" --> ros["ROS 2 workspace<br/>ros2_ws/src (8 packages)"]
    ros <--> gz["Gazebo Harmonic<br/>CW plugin, camera"]
    traces --> obs["Observability bridge<br/>WebSocket :8765"]
    ros -- "--ros topics" --> obs
    obs --> console["Mission console<br/>(browser)"]
```

Three rules shape the code:

1. **One source of truth for physics and safety.** The envelope, the brake and the glideslope live
   once, in `spaceforge_mvp`. The ROS packages import them; the browser port is checked against
   them by fixtures generated from the Python code.
2. **One unit convention.** 0.1 m/s² per unit command on 1 kg, pinned in `spaceforge_mvp/config.py`
   (section 2.3).
3. **Trust flows one way.** Anything that proposes (a policy, a planner, a person) is untrusted.
   Only the filter (Python) or `mission_ctrl` (ROS) decides what reaches the thrusters.

### 3.2 One step of the Python environment

```mermaid
sequenceDiagram
    participant P as Pilot
    participant F as Safety filter
    participant E as Environment
    participant D as CW dynamics
    E->>P: observation (10 values, possibly noisy or frozen)
    P->>F: command in [-1, 1]³
    F->>F: v1/v2 check, maybe substitute or brake
    F->>E: applied command (+ override flag and reason)
    E->>E: faults: stuck axis, bias, dropout
    E->>E: randomization: mass, effectiveness, noise
    E->>D: acceleration = applied × 0.1 m/s²
    D-->>E: next state (exact STM step, dt = 1 s)
    E->>E: fuel, swept collision check, reward, termination
```

Episode ends: **docked** (inside 0.5 m and under 0.1 m/s), **collision** (the step passed through
the 0.5 m sphere at 0.1 m/s or faster, checked at 10 points through the step, so a fast vehicle
cannot jump over it), **fuel** (empty), **out of bounds** (beyond 100 m) and **timeout** (300
steps).

### 3.3 Python core modules

| Module | Responsibility |
|---|---|
| `config.py` | authority, mass, fuel floor, envelope parameters (`SafetyConfig`, `ActuatorConfig`) |
| `core/cw_dynamics.py` | the exact CW state transition |
| `env/spacecraft_env.py` | `SpacecraftEnv` (Gymnasium), faults, randomization, reward breakdown, `swept_collision` |
| `control/glideslope.py` | glideslope law and the direct test law |
| `control/rta.py` | v2 filter, `envelope_correction`, `speed_sized_brake` |
| `safety/mission_safety.py` | v1 interlock, `closing_speed_limit`, `predict_unsafe` |
| `simulate.py` | command-line mission runner writing mission, telemetry and metrics JSON |
| `training/train.py`, `eval/run_eval.py` | PPO training and evaluation |
| `eval/validation_matrix.py` | both pilots under nominal, randomized and fault conditions, plus probes of the ROS libraries |
| `viz/record.py`, `viz/scenarios.py` | record episodes as traces; the five reference scenarios |
| `viz/lab/` | the browser simulator sources (`sim.js` port, `app.js` UI, `policy.js` weights) |
| `viz/lab_export.py`, `viz/dashboard.py` | generate weights and fixtures; bundle the page into `dashboard.html` |
| `viz/render.py`, `make_videos.py` | MP4 rendering |

### 3.4 The ROS 2 workspace

| Package | Role | Main executables |
|---|---|---|
| `spaceforge_gazebo` | Gazebo world, C++ CW plugin (fuel, command timeout), C++ ROS bridge | `spaceforge_sim_bridge`, `leo_orbit.launch.py`, `docking.launch.py` |
| `spaceforge_mission_ctrl` | the safety boundary: goal validation, envelope filtering, override events | `spaceforge-mission-ctrl`, `spaceforge-goal` |
| `spaceforge_rl_env` | Gymnasium env over ROS topics (or a mock transport); glideslope guidance node | `spaceforge-glideslope` |
| `spaceforge_rl_trainer` | PPO/SAC training against `rl_env`, with reports | `spaceforge-rl-train` |
| `spaceforge_auto_trainer` | curriculum manager and Optuna hyperparameter search driving real training | `spaceforge-auto-train` |
| `spaceforge_perception` | camera image → target pose (blob detector + OpenCV PnP) | `spaceforge-perception` |
| `spaceforge_llm_planner` | LLM that proposes goals only; `mission_ctrl` judges them | library (`LLMPlanner`) |
| `spaceforge_observability` | telemetry bridge, replay, browser console | `spaceforge-observability` |

### 3.5 The closed docking loop in Gazebo

`docking.launch.py` wires this:

```mermaid
flowchart LR
    subgraph gazebo["Gazebo Harmonic"]
        plugin["CW plugin<br/>propagates chaser,<br/>fuel, 0.5 s cmd timeout"]
        cam["chaser camera<br/>640×480, 10 Hz"]
    end
    bridge["sim_bridge (C++)"]
    gs["glideslope<br/>(spaceforge-glideslope)"]
    mc["mission_ctrl"]
    goal["goal<br/>(spaceforge-goal)"]
    per["perception"]

    plugin -- "pose, velocity, fuel" --> bridge
    cam -- image --> bridge
    bridge -- "/clock" --> all(("every node<br/>uses sim time"))
    bridge -- "/spaceforge/chaser/odometry" --> gs
    bridge -- "/spaceforge/chaser/odometry<br/>/spaceforge/chaser/fuel" --> mc
    goal -- "/spaceforge/mission/goal<br/>DOCK, JSON, 1 Hz" --> mc
    gs -- "/spaceforge/guidance/wrench<br/>(a request, N)" --> mc
    mc -- "/spaceforge/chaser/cmd_wrench<br/>(filtered, N)" --> bridge
    mc -- "/spaceforge/mission/override_events" --> log[("why it<br/>intervened")]
    bridge -- "force ÷ 1 kg → command/accel" --> plugin
    bridge -- "camera/image_raw, camera_info" --> per
    per -- "/spaceforge/perception/target_pose<br/>status, detections" --> out[("pose from<br/>the camera")]
```

Things worth knowing about this loop:

- **The guidance node never commands the thrusters.** It publishes a *request* on
  `/spaceforge/guidance/wrench`. Only `mission_ctrl` publishes `cmd_wrench`.
- **`mission_ctrl` runs on each odometry message** (50 Hz). Without a goal it publishes nothing.
  Without a fuel reading it treats the tank as empty. A request older than 0.5 s counts as zero.
- **The plugin drops any command older than 0.5 s of simulation time.** If `mission_ctrl` dies,
  the thrusters stop by themselves.
- **Simulation time everywhere.** The bridge publishes absolute `/clock`; every node runs with
  `use_sim_time`, so `rate:=50` (five times real time) changes nothing but wall-clock duration.
- **Gazebo's own physics does not move the chaser.** The plugin owns the state and places the model
  each update with the exact CW step, so Gazebo matches the Python simulator, not a numerical
  integrator.
- **Perception only watches.** It reports the target pose from the camera; nothing in the loop
  uses it to steer yet (the glideslope uses odometry). In the last metre the markers leave the
  camera's field of view and the status turns to `NO_DETECTION`.

### 3.6 Trust boundaries

```mermaid
flowchart LR
    llm["LLM planner"] -- "semantic goals only<br/>(no force fields allowed)" --> mc
    human["operator / goal JSON"] -- goals --> mc
    pol["PPO / glideslope / any controller"] -- "wrench requests" --> mc
    per["perception"] -. "pose (informational)" .-> nobody(( ))
    mc["mission_ctrl<br/>validate goal →<br/>filter command"] -- "the only path<br/>to thrust" --> thr["thrusters<br/>(Gazebo plugin)"]
    thr -- "own 0.5 s timeout<br/>and 0.1 m/s² clamp" --> thr
```

- The **LLM planner** has no actuator API at all. A proposal with a force, thrust or command field,
  an unknown field, a wrong schema version, contradictory goals or injection-like text is rejected
  and becomes SAFE_HOLD. Low fuel or stale telemetry skip the LLM entirely.
- **`mission_ctrl`** validates goals (finite values, timeouts, limits, fresh telemetry, fuel above
  the floor; only DOCK may target inside 5 m) and then filters commands against the envelope. Every
  change it makes is an `OverrideEvent` with a stable reason code.
- The **Gazebo plugin** is the last line: it clamps to the authority and drops stale commands.

### 3.7 How correctness is checked

| Check | What it guarantees |
|---|---|
| `spaceforge_mvp/tests` (pytest) | physics, environment, filters, recording, the shipped checkpoint docks, regressions of every fixed bug |
| `viz/lab/sim.test.js` (1063 checks) | the browser port matches Python: dynamics, both filters, glideslope, PPO actions, 12 full episodes step by step |
| `tests/test_lab_export.py` | the page's weights and fixtures still match the Python code and checkpoint |
| ROS package tests without ROS (pytest) | `mission_ctrl`, planner, perception, trainers, observability logic |
| `colcon test` in Humble + Harmonic | the C++ plugin and bridge, the bridge contract, a live Gazebo bridge test, and a live closed-loop docking in Gazebo with perception |
| dashboard `state.test.js` and browser smoke | the mission console's state logic and boot in jsdom |

CI (`.github/workflows/`) runs all of these: `ci.yml` (Python and offline ROS tests, validation
matrix smoke, browser parity), `frontend.yml` (console), `lint.yml` (ruff), `ros.yml` (colcon,
live Gazebo).

---

## 4. Operating it

Pick the level you need. Each one works without the ones below it.

| I want to | Go to | Needs |
|---|---|---|
| see it work, try pilots and filters | [4.1 Browser simulator](#41-browser-simulator) | a browser |
| run missions, train, evaluate from Python | [4.2 Python](#42-python) | Python 3.10-3.12 |
| watch a run in the mission console | [4.3 Mission console](#43-mission-console) | Python, a browser |
| use mission_ctrl or the LLM planner as libraries | [4.4 Libraries](#44-mission_ctrl-and-the-llm-planner-as-libraries) | Python |
| run the full ROS 2 + Gazebo stack | [4.5 ROS 2 and Gazebo](#45-ros-2-and-gazebo) | Docker (or a Humble + Harmonic host) |
| reach any of it from another machine | [4.6 Remote access](#46-remote-access) | SSH or Tailscale |

### 4.1 Browser simulator

Open `spaceforge_mvp/viz/dashboard.html` in any modern browser. It is self-contained (no server,
no network) and runs the real simulator, both filters and the trained PPO network in the page.

**Layout.** Setup on the left, the scene and charts in the middle, live telemetry on the right,
playback at the bottom.

**Fly tab: one flight.**

1. Pick a **scenario** on the left. Each one sets the pilot, filter, start and faults:

   | Scenario | What it shows |
   |---|---|
   | Glideslope approach | the classical law docking cleanly; the filter never acts |
   | PPO approach | the learned policy; watch the filter take over on the way in |
   | Direct thrust, R-bar / oblique | the bad pilot; switch the filter between Off, v1 and v2 to see crash, slower crash, dock |
   | Low fuel with leak | 7% fuel draining; the fuel floor |
   | Stuck thruster | one thruster stuck on; how the filter copes |
   | Manual | you fly with W/S, A/D, Q/E |

2. Or set the parts yourself: **Pilot**, **Safety filter**, **Faults** (switches take effect
   mid-flight) and **Start position** (click to unfold; or click the scene in the Orbit plane or
   Cross-track view to place the start).
3. Press **Play** or Space. Choose the speed at the bottom right (5× to 100×). **Step** advances one
   second; the timeline scrubs back through the flight.

**What to watch:**

- The badge at the top left of the scene says who is flying this step: the pilot, the **backup**
  glideslope (amber), a **brake** (orange), a **veto** (violet), or the outcome (green docked, red
  collision).
- **Closing speed vs range**: the red line is the v2 envelope, the dashed line 0.2 m/s, the green
  box the capture zone. The flight's path should stay under the red line.
- **Range and speed vs time**: range on a log scale and speed, against the 5 m and 0.5 m lines.
- **Right panel**: range, closing speed, Δv, number of interventions, a gauge of closing speed
  against the current limit, fuel with the 5% floor, and the thrust on each axis (bar: applied,
  tick: what the pilot asked for).
- **Events**: entering 5 m, every takeover and its reason, the outcome.

**Compare tab.** Flies one start three times at once, with no filter, v1 and v2, and shows the three
outcomes side by side. Same pilot, start and faults; only the filter differs. Try it with the
direct pilot.

**Monte Carlo tab.** Flies many random starts with each filter and the pilot chosen on the left.
Choose the number of episodes, the conditions (nominal, randomized, faults; the fault switches on
the left are added on top) and the start box. The scatter shows each start coloured by outcome;
**click a point to fly exactly that episode** in the Fly tab (same conditions and random stream).

**Keys:** `1` `2` `3` tabs, Space play/pause, `.` step, `R` reset, `←` `→` scrub (Shift: 10 steps),
`V` next view, `F` fit, `W/S` `A/D` `Q/E` thrust in manual. **URL parameters** open a state
directly, for example `dashboard.html#tab=compare&scenario=oblique`.

**Experiments worth running:**

1. Direct thrust, oblique → Compare → Play. Off crashes, v1 crashes slower, v2 docks.
2. PPO approach with the filter Off, then v2: compare the closing-speed charts at the 5 m line.
3. Glideslope with Sensor freeze and Thrust bias on: it still docks, using more Δv.
4. Manual: try to dock from 15 m without the filter. Then with v2.
5. Monte Carlo, direct pilot, close start box, 250 episodes: the published 247 / 137 / 0 collisions.

### 4.2 Python

**Install** (Python 3.10-3.12; CPU torch first to avoid several GB of CUDA libraries):

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install torch --index-url https://download.pytorch.org/whl/cpu
pip install -r requirements.txt && pip install -e .
pytest -q                                   # 260 passed, 12 skipped in the base environment
```

**Fly one mission:**

```bash
python3 -m spaceforge_mvp.simulate --controller glideslope --safety v2 \
  --start-pos 12 -7 3.5 --target-pos 0 0 0 --start-vel 0 0 0 --target-vel 0 0 0 \
  --fuel 1.0 --duration 300 --dt 1 --mean-motion 0.00113 --seed 42 --output-dir runs/demo
```

`--controller` is `glideslope`, `rl` (add `--checkpoint checkpoints/ppo_spacecraft_final.zip`) or
`hot` (the direct law). `--safety` is `off`, `v1` or `v2`. The run writes `mission.json` (inputs),
`telemetry.json` (one frame per step) and `metrics.json` (outcome) to `--output-dir`; section 5
explains the fields. This exact command docks in 98 steps at 0.49 m and 0.017 m/s.

**Evaluate the shipped policy, run the validation matrix:**

```bash
python3 -m spaceforge_mvp.eval.run_eval --checkpoint checkpoints/ppo_spacecraft_final.zip --episodes 50
python3 -m spaceforge_mvp.eval.validation_matrix --episodes 120 --seed 0                    # glideslope
python3 -m spaceforge_mvp.eval.validation_matrix --episodes 120 --seed 0 --controller ppo   # PPO
```

Put the ROS package directories on `PYTHONPATH` (see [results.md](results.md#validation-matrix))
and the matrix also probes perception, the LLM planner and the curriculum.

**Train a policy:**

```bash
python3 -m spaceforge_mvp.training.train --total_timesteps 300000 --save_freq 50000 --seed 1
```

Snapshots go to `runs/ppo/`. Training is unstable (one run's snapshots scored 100, 58, 31, 1, 86
and 98% on held-out seeds), so evaluate every snapshot on held-out seeds and keep the best, as
`checkpoints/ppo_spacecraft_final.metadata.json` documents for the shipped one. After replacing the
checkpoint, regenerate the browser's weights and fixtures (`python3 -m spaceforge_mvp.viz.lab_export`),
rebuild the page (`python3 -m spaceforge_mvp.viz.dashboard`) and run
`node spaceforge_mvp/viz/lab/sim.test.js`.

**Recordings and videos:** `python3 -m spaceforge_mvp.viz.scenarios` rewrites the five reference
traces in `viz/scenarios/`; `python3 -m spaceforge_mvp.viz.make_videos --film` renders MP4s (needs
`ffmpeg`).

### 4.3 Mission console

The console (`ros2_ws/src/spaceforge_observability/dashboard/`) shows a run as it happens: 3D
trajectory, range, speed, fuel, commanded and applied thrust in newtons, safety events, and panels
for training, curriculum and LLM traces. It gets data from the **bridge**, a WebSocket server that
either replays recordings or forwards ROS topics.

```bash
export PYTHONPATH=$PWD:$PWD/ros2_ws/src/spaceforge_observability
pip install websockets                                     # 14 or newer

# terminal 1: replay a recorded docking (or runs/demo/telemetry.json, training reports, ...)
python3 -m spaceforge_observability.cli --replay spaceforge_mvp/viz/scenarios/docking.json --replay-speed 1

# terminal 2: serve the console
cd ros2_ws/src/spaceforge_observability/dashboard && python3 -m http.server 8080
```

Open `http://localhost:8080`. It connects to `ws://127.0.0.1:8765` by itself (the address box at
the top changes it). The **Mission**, **Telemetry** and **Events** views show the live stream;
**Replay** loads an envelope JSON file and lets you scrub it. Streams the bridge has not heard from
recently are listed as stale at the top; for a docking replay, the training, curriculum and LLM
streams are always stale because the recording does not contain them.

The bridge listens on 127.0.0.1 only and accepts browser connections only from localhost pages
(add others with `--allow-origin REGEX`). Any connected client can also publish, so do not expose
it to an untrusted network. With a sourced ROS 2 environment, `--ros` forwards live topics. It
subscribes to the generic names `odometry`, `fuel`, `commanded_wrench`, `applied_wrench`,
`target_pose`, `override_events` and `status`, so remap them to the run's topics after
`--ros-args` (`docker/ros.sh dock` does all of this for you, section 4.5):

```bash
ros2 run spaceforge_observability spaceforge-observability --ros --ros-args -p use_sim_time:=true \
  -r odometry:=/spaceforge/chaser/odometry -r fuel:=/spaceforge/chaser/fuel \
  -r commanded_wrench:=/spaceforge/guidance/wrench -r applied_wrench:=/spaceforge/chaser/cmd_wrench \
  -r override_events:=/spaceforge/mission/override_events \
  -r target_pose:=/spaceforge/perception/target_pose -r status:=/spaceforge/perception/status
```

### 4.4 mission_ctrl and the LLM planner as libraries

Neither needs ROS to run. With `PYTHONPATH` including `ros2_ws/src/spaceforge_mission_ctrl` and
`ros2_ws/src/spaceforge_llm_planner`:

```python
from spaceforge_mission_ctrl import MissionController, Telemetry, ActuatorCommand, GoalSpec, GoalType
from spaceforge_llm_planner import LLMPlanner, OfflineMockProvider

now = 1_000_000_000                                   # ns; telemetry must be fresh relative to this
mc = MissionController()
dock = GoalSpec(GoalType.DOCK, desired_distance_m=0.0, desired_closing_speed_mps=0.05, timeout_s=300.0)

# 10 m out, at rest: full thrust toward the target is allowed
r, _ = mc.step(dock, Telemetry((10, 0, 0), (0, 0, 0), 1.0, now), ActuatorCommand((-0.1, 0, 0), (0, 0, 0)), now)
print(r.code.value, r.applied.force_n)                # ACCEPTED (-0.1, 0, 0)

# 6 m out, closing at 0.8 m/s: the same command is replaced by a brake
r, event = mc.step(dock, Telemetry((6, 0, 0), (-0.8, 0, 0), 1.0, now), ActuatorCommand((-0.1, 0, 0), (0, 0, 0)), now)
print(r.code.value, r.applied.force_n)                # CLOSING_SPEED_EXCEEDED (0.1, 0.0, 0.0)

# The planner: a provider proposes, mission_ctrl decides
proposal = {"schema_version": "1.0", "proposal_id": "p1", "prompt_version": "v1", "rationale": "dock",
            "goals": [{"goal_type": "DOCK", "desired_distance_m": 0.0,
                       "desired_closing_speed_mps": 0.05, "timeout_s": 300}]}
planner = LLMPlanner(OfflineMockProvider([proposal]), MissionController(),
                     lambda: {"distance_m": 10.0, "fuel_fraction": 1.0})
d = planner.plan(Telemetry((10, 0, 0), (0, 0, 0), 1.0, now), now)
print(d.accepted, d.goal_type)                        # True DOCK
```

A proposal that contains an actuator field (for example `"force_n": [5, 0, 0]`) comes back as
`False SAFE_HOLD`. For a real model, use `GeminiProvider(api_key, model=...)` or
`OpenAICompatibleProvider(...)` instead of the mock; set per-token prices so the cost limit means
something. `decision.trace` records every attempt, token count, cost and verdict.

### 4.5 ROS 2 and Gazebo

The easy way is Docker; nothing ROS-related gets installed on your machine.

**Build the image once** (about 5 GB; 5-15 minutes depending on the connection):

```bash
docker build -f docker/ros.Dockerfile -t spaceforge-ros .
```

**Then use `docker/ros.sh`.** Each command copies the repository into a fresh container (your
checkout is mounted read-only), builds the workspace, and runs:

```bash
docker/ros.sh test     # build + every colcon test, including the live Gazebo docking; logs in runs/ros/
docker/ros.sh dock     # fly the closed-loop docking in Gazebo, headless, 5x real time; Ctrl-C stops it
docker/ros.sh shell    # a shell inside, with ROS and the workspace sourced
```

**While `dock` is running**, from another terminal:

```bash
docker/ros.sh topic list
docker/ros.sh topic echo /spaceforge/chaser/odometry --field pose.pose.position
docker/ros.sh topic echo /spaceforge/mission/override_events     # what mission_ctrl changed, and why
docker/ros.sh topic echo /spaceforge/perception/target_pose      # target pose seen by the camera
docker/ros.sh topic echo /spaceforge/chaser/fuel
```

`dock` also starts the telemetry bridge with `--ros` on `127.0.0.1:8765`, remapped to the
docking topics and on simulation time, so the mission console from section 4.3 (serve
`dashboard/` and open `http://localhost:8080`; do not run a replay bridge at the same time) shows
the Gazebo flight live: range, speed, fuel, commanded and applied thrust, the camera pose.

The chaser starts 20 m out on R-bar, crosses the 5 m boundary at about 0.18 m/s and docks after
about 111 s of simulation time (measured: 0.499 m at 0.017 m/s), which is about 22 s at the default
`RATE=50`. `RATE=10 docker/ros.sh dock` runs it in real time, which is easier to watch. After
docking the chaser stays docked until you stop it.

**Fly a different goal.** Extra arguments go to the launch file. `goal_json` replaces the default
DOCK goal with any `GoalSpec` JSON; `perception:=false` skips the camera pipeline:

```bash
docker/ros.sh dock 'goal_json:={"goal_type": "SAFE_HOLD", "timeout_s": 60}'   # zero thrust, drifts with the orbit
docker/ros.sh dock perception:=false
```

The goal node republishes its goal every second, so a goal published by hand with
`ros2 topic pub` is replaced within a second. Use `goal_json` instead.

**With the Gazebo GUI** you need a display: run on a ROS host directly (below) with
`headless:=false`, or give the container your X server.

**Without Docker**, on Ubuntu 22.04 with ROS 2 Humble and Gazebo Harmonic installed (the
`ros.yml` CI job is the reference):

```bash
sudo apt install ros-humble-vision-msgs libegl1 libgl1-mesa-dri
pip install torch --index-url https://download.pytorch.org/whl/cpu
pip install -r requirements.txt pyyaml optuna websockets opencv-python-headless==4.10.0.84 && pip install -e .
pip install setuptools==58.2.0          # newer setuptools breaks ament_python builds on Humble
source /opt/ros/humble/setup.bash
colcon build --cmake-args -DBUILD_TESTING=ON && source install/setup.bash
colcon test && colcon test-result --verbose
ros2 launch spaceforge_gazebo docking.launch.py headless:=true rate:=50
```

**Training on the ROS-side environment.** In a colcon workspace the Python executables live in
`install/<package>/lib/<package>/`, not on `PATH`, so start them with `ros2 run` (inside
`docker/ros.sh shell`, from `/ws`):

```bash
ros2 run spaceforge_rl_trainer spaceforge-rl-train --config ros2_ws/src/spaceforge_rl_trainer/config/stage1_ppo.yaml
ros2 run spaceforge_auto_trainer spaceforge-auto-train hpo --trials 10 --timesteps 20000 --output-dir runs/hpo
ros2 run spaceforge_auto_trainer spaceforge-auto-train curriculum --rounds 5 --timesteps 50000 --output-dir runs/curriculum
```

Without ROS, the same programs run as modules with the packages on `PYTHONPATH`:

```bash
export PYTHONPATH=$PWD:$(ls -d $PWD/ros2_ws/src/* | tr '\n' :)
python3 -m spaceforge_rl_trainer.cli --config ros2_ws/src/spaceforge_rl_trainer/config/stage1_ppo.yaml
python3 -m spaceforge_auto_trainer.runner curriculum --rounds 5 --timesteps 50000 --output-dir runs/curriculum
```

These train against the mock transport (the Python simulator behind the ROS contract), which is
fast and deterministic. Only curriculum stages 1 (1-D approach) and 2 (3-D, random starts within
20 m) have environments; a curriculum run that reaches stage 3 stops and says so.

### 4.6 Remote access

Everything binds to 127.0.0.1 on purpose. To use it from another machine:

- **SSH tunnel:** `ssh -L 8000:localhost:8000 -L 8080:localhost:8080 -L 8765:localhost:8765 host`,
  then use `localhost` URLs on your own machine as if it were local.
- **Tailscale** (tailnet only, HTTPS): on the host, `tailscale serve --bg --https=8080
  http://127.0.0.1:8080`, the same for 8000 and 8765, and start the bridge with
  `--allow-origin "https://HOST\.TAILNET\.ts\.net(:\d+)?"` (for a live Gazebo run:
  `BRIDGE_ALLOW_ORIGIN='https://HOST\.TAILNET\.ts\.net(:\d+)?' docker/ros.sh dock`). When the
  console is opened from a host other than localhost, it connects to the bridge on that same host
  over `wss://` port 8765. Never use `tailscale funnel` for the bridge: that makes it public.

---

## 5. Reading the outputs

**`metrics.json`** (from `simulate`, and the summary of every recorded trace):

| Field | Meaning |
|---|---|
| `success` | docked |
| `terminal_reason` | `docked`, `collision`, `fuel`, `out_of_bounds` or `timeout` |
| `steps`, `duration` | steps flown and seconds of simulated time |
| `start_dist`, `end_dist`, `min_dist` | range at start, end and closest approach (m) |
| `end_speed` | speed at the end (m/s) |
| `continuous_min_dist`, `continuous_min_speed`, `penetrated` | the same, re-flown at 10 ms between steps; `penetrated` means the 1 s steps jumped through the capture sphere |
| `fuel_used`, `dv` | fraction of the tank used; total Δv (m/s) |
| `overrides` | steps on which the filter changed the command |
| `max_accel`, `max_steps` | the authority and step budget the run used |

**`telemetry.json`**: one frame per step with `t`, `pos`, `vel`, `cmd` (the pilot's command),
`applied` (after the filter), `executed` (after faults), `override` (the filter's reason, or null),
`dist`, `speed`, `fuel`, `dv`.

**`mission_ctrl` reason codes** (in `FilterResult.code` and each `OverrideEvent`):

| Code | Meaning |
|---|---|
| `ACCEPTED` | command passed unchanged |
| `COMMAND_CLIPPED` | reduced to the configured or goal force limit |
| `CLOSING_SPEED_EXCEEDED` | would leave the envelope; replaced by zero thrust or a brake |
| `KEEP_OUT_VIOLATION` | a standoff goal asked for a distance inside 5 m |
| `FUEL_BELOW_FLOOR` | under 5% fuel (or fuel unknown); hold, brake only if needed |
| `STALE_TELEMETRY` | odometry too old (or from the future); hold |
| `SAFE_HOLD_ENFORCED`, `ABORT_ENFORCED` | the goal itself asked to hold or abort |
| `INVALID_GOAL_TYPE`, `INVALID_VECTOR`, `INVALID_TIMEOUT` | the goal was malformed |
| `ACTUATOR_LIMIT_EXCEEDED` | the goal asked for more force than the configuration allows |

**Perception statuses** (`/spaceforge/perception/status`): `VALID`, `NO_DETECTION`,
`AMBIGUOUS_PNP` (two pose solutions fit equally well but disagree on position), `BAD_CALIBRATION`,
`STALE_IMAGE`, `INVALID_DETECTION`, `SOLVER_UNAVAILABLE`, `FRAME_ERROR`.

**Telemetry envelopes** (bridge and console): `{schema_version, stream, seq, stamp_ns, frame_id,
payload}` with streams `odometry`, `target_pose`, `commanded`, `applied_command`, `fuel`,
`safety_event`, `episode_metrics`, `curriculum_state`, `tensorboard`, `llm_trace`. Forces in
newtons. Full schema: `ros2_ws/src/spaceforge_observability/TELEMETRY_SCHEMA.md`.

---

## 6. What has been verified, and what has not

Verified by measurement or a test that runs in CI:

| Claim | Evidence |
|---|---|
| Glideslope docks every start within 20 m | 200/200, and 500/500 under v1 and v2 |
| The shipped PPO policy docks every start | 500/500 per filter; 120/120 at every validation-matrix level, including randomization and faults |
| v2 keeps PPO under the 0.2 m/s gate at 5 m | fastest entry 0.194 m/s (0.958 m/s without v2) |
| v2 docks the direct law; v1 and no filter do not | 250 docked / 137 collisions / 247 collisions |
| Browser = Python | 1063/1063 parity checks, 12 episodes step by step |
| Gazebo physics = Python physics | same transition matrix; RK4 agrees to 4.5e-11 m |
| ROS safety boundary works in closed loop | `mission_ctrl` + glideslope: 200/200 docked; + direct law: 0 collisions |
| Full stack in Gazebo | `test_gazebo_docking`: the chaser starts 20 m out and docks through `mission_ctrl` with no fast pass through the capture sphere, and perception reports a pose from the rendered camera |
| Live telemetry from Gazebo | `docker/ros.sh dock`: the bridge forwards odometry, fuel, commanded and applied thrust and the camera pose to the console, watched over a tailnet (checked by hand, not in CI) |
| Camera pose accuracy | 0.04 m mean error at 0.5 px keypoint noise, 0.08 m at 1 px, targets 2-10 m away |
| LLM planner boundary | 20/20 valid proposals accepted, 25/25 hostile ones rejected (mock provider) |

The Python suite passed all 272 tests with optional adapters installed. The affected offline ROS Python packages passed 101 tests. See the [evidence report](verification_evidence.md) for the scope of these results.

Not verified, or known to be limited:

- **No hardware**, and no hardware-in-the-loop rig.
- **The point-mass chaser has no attitude.** Torque commands are accepted and ignored by Gazebo.
- **Perception does not steer.** The docking loop flies on odometry; the camera pose is checked,
  not used.
- **`mission_ctrl` has no backup pilot.** It prevents collisions but cannot fly a bad pilot in to
  dock (the direct law times out under it). The Python v2 filter can.
- **PPO training is unstable** from snapshot to snapshot; the shipped policy was selected, not
  reliably reproduced.
- **Curriculum stages 3-5** (tumbling target, debris, inspection) are names without environments.
- **The browser matches Python step by step only without noise**; with noise or randomization it
  uses its own random generator, so outcomes agree statistically, not exactly.
- **The safety envelope is tested, not proved.** Nothing here is a formal verification.

---

## 7. Extending it

| Change | Do this |
|---|---|
| Add a pilot | write `f(state or obs) -> command in [-1, 1]³` in `control/`; add it to `simulate.py`'s `--controller` choices and, for the browser, to `PILOTS` and `controllerFor` in `viz/lab/app.js` |
| Change the physics, a filter or the envelope | change the Python first; run `python3 -m spaceforge_mvp.viz.lab_export`, port the change to `viz/lab/sim.js` until `node spaceforge_mvp/viz/lab/sim.test.js` passes, then `python3 -m spaceforge_mvp.viz.dashboard` |
| Change the authority or mass | `spaceforge_mvp/config.py`; the ROS defaults derive from it, but the Gazebo world SDF (`max_accel`) and bridge (`chaser_mass_kg`) have their own parameters |
| Add a fault | `env/spacecraft_env.py` (Python), `sim.js` and `FAULTS` in `app.js` (browser) |
| Add a scenario to the browser | an entry in `SCENARIOS` in `app.js` |
| Add a goal type | `GoalType` and validation in `spaceforge_mission_ctrl`, then the planner's schema and tools |
| Add a telemetry stream | `TELEMETRY_SCHEMA.md`, the validator in `spaceforge_observability/schema.py`, `state.js` |
| Change the browser UI | edit `viz/lab/` (serve the repository and open `viz/lab/index.html` while working), then rebuild `dashboard.html` |

Every change should keep the three rules from section 3.1: one source of truth, one unit
convention, trust flowing one way.

---

## 8. Glossary

| Term | Meaning |
|---|---|
| Authority | the acceleration one unit of normalized command produces (0.1 m/s²) |
| Backup controller | the controller the v2 filter switches to (the glideslope) |
| Braking curve | the outer part of the envelope: the fastest closing speed from which the chaser can still slow to 0.2 m/s by 5 m |
| Capture sphere | 0.5 m around the target; inside it under 0.1 m/s is docked, at or above is a collision |
| Closing speed | rate at which range shrinks |
| CW (Clohessy-Wiltshire) | linearized equations of relative motion near a circular orbit |
| Δv | total velocity change produced by the thrusters; the cost of a manoeuvre |
| Domain randomization | varying mass, thrust and sensor noise between episodes so a policy cannot overfit one vehicle |
| Envelope | the closing-speed limit as a function of range |
| Glideslope | guidance that commands an approach speed proportional to range |
| H-bar, R-bar, V-bar | cross-track, radial and along-track axes |
| Keep-out sphere | 5 m around the target, where closing speed must stay under 0.2 m/s |
| LVLH / Hill frame | the target-centred frame everything is expressed in |
| `mission_ctrl` | the ROS safety boundary: validates goals and filters commands |
| Override / takeover / intervention | a step where the filter changed the pilot's command |
| PnP (IPPE, SQPnP) | solving a camera pose from known 3D points and their pixels |
| PPO | Proximal Policy Optimization, the reinforcement learning algorithm used |
| Runtime assurance, Simplex | monitor an unverified controller and hand over to a verified one before it does something unsafe |
| STM | state transition matrix; the exact solution of the CW equations over one step |
| Sim time | simulation clock published by Gazebo on `/clock`; every node runs on it |
