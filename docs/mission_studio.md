# Mission Studio

## First flight

Use [the Python setup](usage.md#install) from the repository root. Python 3.12 with CPU PyTorch,
NumPy 1.26.4 and OpenCV 4.10.0.84 is the tested combination. The application serves its own
Three.js bundle, images and detector weights. No Node build or model download is needed to fly.

```bash
python3 -m spaceforge_mvp.web.server --port 8000
```

Open [the studio](http://127.0.0.1:8000). Keep the default loopback binding on a trusted machine.
Accounts are optional locally. Guests share a workspace, including saved prompts and replays.
Use **Explore → Account** for a personal logbook and [verified challenges](marketplace.md).
Cloud training requires a verified account. See [deployment](deployment.md) for setup.

1. **Describe.** Try “Dock a medium rocket with the station above Earth. Train for 24 attempts.”
   The local parser understands goals, spacecraft styles, numeric settings and phrases such as
   “three asteroid fields”, “engine failure at 60 seconds” and “solar storm from 80 to 95 seconds”.
2. **Customize.** Choose a design, rotate it and adjust the paint. The rocket class changes the
   propulsion and stage count. All eight designs work with all three classes and are cosmetic.
   Inspect the assumptions and set the seed, fuel, payload, difficulty and time limit.
3. **Preview.** Select **Preview mission** to check a reference flight. The gold path and
   phase times are estimates. Select a cue to jump to it or **Edit mission** to revise the plan.
   A hazard after the reference flight ends can still affect slower attempts.
4. **Train.** Start training. Try **Live feed**, **4 in parallel** or a particular attempt.
   The grid compares flights at the same fraction of their duration. **Follow live** rejoins the
   stream. **Stop training** keeps finished attempts. Leaving for another mission asks first.
5. **Report.** Check how many flights met the goal, the rolling scores, common failures and
   the saved pilot's replay. Select an improvement and **Apply and retrain**. The new run has a
   separate report with a before-and-after comparison as long as its parent is still saved.

## Review a flight plan

Inspect the units, permitted ranges and origin of each setting before training. Lock values
that should survive a new prompt. Preview shows the ideal speed budget, thrust-to-weight ratio,
hazard exposure and the outcome of a seeded reference flight. A warning gives a reason to revise
the settings or try the flight anyway. Compare the report's seed, model version and spec hash
before interpreting changes across runs.

For a Moon or Mars transfer the Earth departure and coast are estimates. Training begins at
arrival. See the [equations and numerical checks](physics_validation.md) and [sources](research.md).

## What the simulator measures

| Goal | Starting point and target |
| --- | --- |
| Launch to orbit | Start on Earth and build horizontal speed at the requested altitude. |
| Enter orbit | Start near Earth, the Moon or Mars above circular speed and brake into orbit. |
| Soft landing | Descend toward a pad. The touchdown must satisfy the speed, tilt and pad radius limits. |
| Station docking | Start 20 m along track and 1.8 m radially from the port. Enter its 0.5 m capture circle below 0.1 m/s. |

The simulation is planar. The renderer compresses distances and exaggerates object sizes for
visibility. Read the telemetry for physical units. Docking uses relative Clohessy–Wiltshire
dynamics and a swept contact check. It begins at rendezvous, without a preceding launch.
Wind needs an atmosphere. Timed windows override a hazard's default schedule and may repeat.
The pilot can finish or crash before a scheduled hazard occurs.

Each attempt starts a new environment. Cross-entropy method (CEM) search samples guidance
parameters in groups of 12. The top two scores guide the next group. Use 24 or more attempts
to see an update. Candidates face the same seeded field and sensor noise. The saved policy is
the highest-scoring success, or the highest-scoring failure if none succeeded. A high score
alone does not mean the objective was met. The Studio policy is separate from the legacy PPO checkpoint.

## Playback and recording

| Keys or control | Action |
| --- | --- |
| Ctrl/⌘ + Enter | Build the mission |
| 1 to 6 | Chase, cockpit, cutaway, mission control, free orbit, top-down |
| Drag, wheel or pinch | Rotate or zoom the free camera or spacecraft preview |
| Arrows, +, −, Home | Rotate, zoom or reset with the 3D canvas focused |
| Double-click | Reset the orbit camera |
| Space, R, V | Play/pause, restart the flight, toggle vision |
| Esc | Close a dialog or exit live feed |

At 1× a flight takes about 12 seconds of playback. The clock shows simulated time. Use the
scrubber, frame buttons, orange markers, event labels, loop and speed selector for closer review.
Quality, camera and audio preferences are kept in the browser. Sound starts off. Auto adapts the
render resolution. High adds bloom and FXAA for a single camera. Low reduces resolution and
disables shadows. WebGL 2 is required for 3D. Reports and telemetry still work without it.

**Vision** sends downscaled JPEGs of the rendered canvas to the local server at most four times
per second while visible. It never uses a webcam. Boxes are estimates and can lag or be wrong.
The pilot uses simulation telemetry. See [detector details and retraining](../spaceforge_mvp/mission/vision/README.md).

**Record clip** starts and stops a browser WebM recording of the rendered scene, telemetry and
optional detections. Use the three-dot menu for **Record this replay** from the beginning.
Keep the tab visible. The browser must support canvas capture and WebM recording.

**Download video** generates a compact flight-map animation from a finished attempt. This
works after training even if recording was off. Reports automatically include the best success
and worst failure when available. An all-failure run labels the best flight as an attempt.
The server uses Pillow and imageio-ffmpeg for H.264 MP4, with animated GIF as the fallback.

## Privacy and files

The optional parser sends the description and parsing instructions only to
`https://api.commandcode.ai/provider/v1/chat/completions`. Set `CMD_API_KEY` in the environment
or an ignored `.env` at the repository root. The default `CMD_MODEL` is
`deepseek/deepseek-v4-flash`. A missing key or bad response selects local parsing. **Use offline
parser** switches a pending request to local parsing. It cannot recall text already sent.
To prevent sending anything, launch with an empty `CMD_API_KEY` as described in [Usage](usage.md#mission-studio).

`runs/mission_sessions/<run>/` holds the mission and saved data. Override this directory's parent
with `MISSION_RUNS_DIR`. Keep one server process per storage directory.

| File | Contents |
| --- | --- |
| `session.json` | Validated settings, scene, status, attempt summaries, parent and video metadata |
| `episodes/<number>.json` | Downsampled telemetry and events for one finished flight |
| `model.json`, `report.json` | Best policy and completed report |
| `videos/attempt-*` | JPEG posters and MP4 or GIF clips |

After a restart, interrupted runs appear as cancelled. They retain completed traces. Browser
downloads are independent of server files. Deleting a run requires confirmation and removes
its server files. Disk usage grows with saved sessions and on-demand exports. Four jobs can
train concurrently. The default delay between flights is 0.25 seconds (`MISSION_TRAIN_PACE`).

## Development checks

```bash
pytest -q
node spaceforge_mvp/viz/lab/sim.test.js
find spaceforge_mvp -type f \( -name '*.js' -o -name '*.cjs' \) -exec node --check {} \;
```

For optional browser testing, install tools in the ignored runs directory. With a local server
on port 8000, the smoke test creates two saved runs, exercises the UI and writes screenshots
and downloads to `runs/studio-smoke/`. It forces offline parsing unless `STUDIO_TEST_LLM=1`.
Use an isolated `MISSION_RUNS_DIR` when testing.

```bash
npm install --prefix runs/studio-tools playwright@1.61.1 three@0.180.0 esbuild@0.25.11
runs/studio-tools/node_modules/.bin/playwright install chromium
export NODE_PATH="$PWD/runs/studio-tools/node_modules"
node spaceforge_mvp/tests/studio_smoke.cjs
# Starts a separate SQLite sandbox on port 18181
node spaceforge_mvp/tests/product_smoke.cjs
```

Set `CHROMIUM_PATH` to use a local Chromium executable. For hardware rendering on Linux
with a supported Vulkan driver, set `STUDIO_TEST_VULKAN=1`. The default uses software rendering
for functional checks. Measure frame rate on the intended GPU at 1440×900 with Balanced selected.
To regenerate the local bundle after changing `three-entry.js`, use the same tools and `NODE_PATH`.

```bash
runs/studio-tools/node_modules/.bin/esbuild spaceforge_mvp/web/three-entry.js \
  --bundle --minify --format=iife --global-name=THREE | \
  sed 's/[[:blank:]]*$//' > spaceforge_mvp/web/static/vendor/three-bundle.js
```

The final command trims trailing spaces in the embedded shaders. Keep the bundle and
Three.js license together in version control.

## From a prompt to a controlled experiment

Decision support only. Not flight certification.

1. Select **Parse locally** and try “Launch into a 400 km orbit with 4 small asteroids at 0.5 km/s, seed 12, train for 2 attempts.” Review units, assumptions and field values. The seed controls the synthetic layout. Two attempts exercise the workflow without establishing performance.
2. Open the reference encounter details. Preview uses the reference controller. After training, compare the selected pilot's goal, impact events and closest clearance across the three particle configurations.
3. Open **Analysis** from the preview. Check the copied settings and select vehicle and force parameters. This separate model excludes the pilot, fuel and payload choices, upgrades and synthetic obstacles. A cross-reference hash identifies the source specification.
4. Run the 3D study and download **Export workspace scenario**. Import that JSON under **Requirements → Import scenarios**. Define acceptance criteria and freeze a baseline before rerunning. The transfer carries a configuration, without approvals or acceptance results.

For a real predicted Earth encounter, choose **Apophis 2029 · JPL data**. Read the [SpaceTry paper review, encounter methods and research priorities](spacetry_review.md).
