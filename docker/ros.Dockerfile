# ROS 2 Humble + Gazebo Harmonic with every Python dependency of the workspace.
# Same packages as the `ros` job in .github/workflows/ros.yml.
#
#   docker build -f docker/ros.Dockerfile -t spaceforge-ros .
#
# The repository is not copied in; mount it at run time (docs/guide.md, "ROS 2 and Gazebo").
FROM ros:humble-ros-base-jammy
ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update && apt-get install -y --no-install-recommends curl gnupg lsb-release ca-certificates \
 && curl -sSL https://packages.osrfoundation.org/gazebo.gpg -o /usr/share/keyrings/pkgs-osrf-archive-keyring.gpg \
 && echo "deb [arch=$(dpkg --print-architecture) signed-by=/usr/share/keyrings/pkgs-osrf-archive-keyring.gpg] http://packages.osrfoundation.org/gazebo/ubuntu-stable jammy main" \
      > /etc/apt/sources.list.d/gazebo-stable.list \
 && apt-get update && apt-get install -y ros-humble-ament-cmake-python ros-humble-vision-msgs \
      python3-colcon-common-extensions gz-harmonic python3-pip libegl1 libgl1-mesa-dri \
 && rm -rf /var/lib/apt/lists/*
COPY requirements.txt /tmp/requirements.txt
ARG PIP="python3 -m pip install --no-cache-dir --timeout 120 --retries 10"
# CPU torch first: the default wheel pulls several GB of CUDA libraries nothing here uses.
# setuptools last: newer versions break ament_python builds against Humble.
RUN $PIP --upgrade pip \
 && $PIP torch --index-url https://download.pytorch.org/whl/cpu \
 && $PIP -r /tmp/requirements.txt pyyaml optuna websockets opencv-python-headless==4.10.0.84 \
 && $PIP setuptools==58.2.0
WORKDIR /ws
