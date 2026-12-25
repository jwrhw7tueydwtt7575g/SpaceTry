# SpaceForge observability

Live telemetry from the ROS stack or from recorded runs. The offline browser simulator
(`spaceforge_mvp/viz/dashboard.html`) is separate and does not need this package.

## Schema first (TELEMETRY_SCHEMA.md)

Every message is `{schema_version: 1, stream, seq, stamp_ns, frame_id, payload}`
over ten streams: odometry, target_pose, commanded, applied_command, fuel,
safety_event, episode_metrics, curriculum_state, tensorboard, llm_trace.
Unknown streams, version mismatches, and invalid payloads are rejected with a
reason and counted; the bridge keeps running.

## Bridge (`spaceforge-observability`)

`spaceforge-observability --replay <artifact.json> [--replay-speed 4] [--port 8765]`
streams recorded artifacts with no ROS or Gazebo: scenario/telemetry traces,
rl_trainer reports, HPO reports, LLM decision traces, curriculum states.
`--ros` additionally forwards the ROS topics odometry, commanded_wrench, applied_wrench, fuel,
target_pose, override_events and status (needs a sourced ROS 2 host). These are relative names:
remap them after `--ros-args`, as `docker/ros.sh dock` does for the Gazebo docking run
(`ros2 run spaceforge_observability spaceforge-observability --ros --ros-args -r odometry:=...`). Replayed commands are
converted to newtons with the trace's recorded authority on a 1 kg vehicle.

Robustness, all tested without sockets: per-client bounded buffers drop the
oldest envelope and count it (slow clients never block others); disconnects
unregister and free buffers; status snapshots flag streams the bridge has not
received within their age bound (its own clock, since replay and simulation
stamps are not wall time); keys named as secrets (api_key, access_token,
Authorization, ...) are redacted before history, fan-out, or logging, matched as
whole words so fields like token_count survive; malformed input gets an error
reply and a counter increment while the connection stays up. Browsers may only
connect from localhost pages unless `--allow-origin` adds another origin.
WebSocket clients are read-only. Publish locally through the ingest interface and keep the bridge on 127.0.0.1.

## Dashboard (`dashboard/`)

React panels + Three.js 3D trajectory at `dashboard/index.html` (React 18.3.1,
ReactDOM 18.3.1 and Three 0.149.0 from unpkg, pinned with integrity hashes). Live mode connects to the bridge with exponential-backoff
reconnect, per-stream filter chips (unsubscribe), stale banners, and scored
safety-event feeds. Replay mode loads envelope JSON files via file picker.
Pure state logic in `dashboard/src/state.js` is UMD and node-tested
(`state.test.js`); without CDN access the page degrades to panels + replay
instead of failing. Serve locally: `python3 -m http.server` in `dashboard/`,
then open the page and connect to the bridge.
