#!/usr/bin/env bash
# Run the ROS 2 workspace inside the spaceforge-ros image (build it first, see docker/ros.Dockerfile).
#
#   docker/ros.sh test          build the workspace and run every colcon test, live Gazebo included
#   docker/ros.sh dock [ARGS]   build, then fly the closed-loop docking in Gazebo (Ctrl-C stops it);
#                               the telemetry bridge streams it on 127.0.0.1:8765 for the console.
#                               ARGS go to the launch file, e.g. perception:=false or
#                               goal_json:='{"goal_type": "SAFE_HOLD", "timeout_s": 60}'
#   docker/ros.sh shell         build, then open a shell with the workspace sourced
#   docker/ros.sh topic ARGS    run `ros2 topic ARGS` inside a running `dock` or `shell` container
#
# The repository is mounted read-only and copied into the container, so builds never write to it.
# Logs go to runs/ros/ (override with SPACEFORGE_OUT). RATE sets Gazebo's speed for `dock`
# (10 = real time, default 50). BRIDGE_PORT moves the bridge off 8765, and BRIDGE_ALLOW_ORIGIN lets
# a console served from another host connect, e.g. BRIDGE_ALLOW_ORIGIN='https://myhost\.example(:\d+)?'.
set -euo pipefail
cmd=${1:-}; shift || true
repo=$(cd "$(dirname "$0")/.." && pwd)
image=${SPACEFORGE_IMAGE:-spaceforge-ros}
name=spaceforge-ros
tty=""; [ -t 0 ] && [ -t 1 ] && tty="-t"

if [ "$cmd" = topic ]; then
  exec docker exec -i $tty "$name" bash -c \
    "source /opt/ros/humble/setup.bash && source /ws/install/setup.bash && ros2 topic $*"
fi

out=${SPACEFORGE_OUT:-$repo/runs/ros}
mkdir -p "$out"
setup="set -e
cp -a /src/. /ws/ && cd /ws && rm -rf build install log .venv
python3 -m pip install -q --no-deps -e . > /out/pip.log 2>&1
source /opt/ros/humble/setup.bash
echo 'building the workspace (log: $out/build.log)'
colcon build --cmake-args -DBUILD_TESTING=ON > /out/build.log 2>&1 || { tail -40 /out/build.log; exit 1; }
chown -R $(id -u):$(id -g) /out
source install/setup.bash
set +e"

case $cmd in
  test) run="$setup
echo 'running colcon test (log: $out/test.log)'
colcon test --event-handlers console_direct+ --return-code-on-test-failure > /out/test.log 2>&1; rc=\$?
colcon test-result --verbose > /out/test-result.txt 2>&1; tail -1 /out/test-result.txt
chown -R $(id -u):$(id -g) /out; exit \$rc" ;;
  dock) run="$setup
ros2 run spaceforge_observability spaceforge-observability --ros --host 0.0.0.0 --port 8765 $(if [ -n "${BRIDGE_ALLOW_ORIGIN:-}" ]; then printf -- '--allow-origin %q' "$BRIDGE_ALLOW_ORIGIN"; fi) \\
  --ros-args -p use_sim_time:=true -r odometry:=/spaceforge/chaser/odometry -r fuel:=/spaceforge/chaser/fuel \\
  -r commanded_wrench:=/spaceforge/guidance/wrench -r applied_wrench:=/spaceforge/chaser/cmd_wrench \\
  -r override_events:=/spaceforge/mission/override_events -r target_pose:=/spaceforge/perception/target_pose \\
  -r status:=/spaceforge/perception/status > /out/bridge.log 2>&1 &
exec ros2 launch spaceforge_gazebo docking.launch.py headless:=true rate:=${RATE:-50} $(if (($#)); then printf '%q ' "$@"; fi)" ;;
  shell) run="$setup
exec bash" ;;
  *) sed -n '2,17p' "$0"; exit 2 ;;
esac

ports=""; [ "$cmd" = dock ] && ports="-p 127.0.0.1:${BRIDGE_PORT:-8765}:8765"   # only dock serves the bridge
docker rm -f "$name" > /dev/null 2>&1 || true
exec docker run --rm -i $tty --name "$name" --shm-size=1g $ports \
  -v "$repo":/src:ro -v "$out":/out "$image" bash -c "$run"
