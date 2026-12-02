#!/bin/bash
# grokbot: start the des02 static-recheck container (run on the host).
# usage: launch_static_recheck_des02.sh
# Refuses if a GPU compute process or ANY container is running.
# Existing image only (no build): dvfs:latest. Clocks reset when the campaign ends
# (errors tolerated: the 4070 Ti cannot reset clocks).
IMG=dvfs:latest
NAME=grokbot_static_recheck
[ "$(hostname -s)" = des02 ] || { echo "run this on des02 (this is $(hostname -s))"; exit 2; }
if [ -n "$(nvidia-smi --query-compute-apps=pid --format=csv,noheader)" ]; then
  echo "GPU busy, not launching:"; nvidia-smi --query-compute-apps=pid,process_name,used_memory --format=csv; exit 3
fi
if [ -n "$(docker ps -q)" ]; then echo "containers running, not launching:"; docker ps --format '{{.Names}} {{.Image}} {{.Status}}'; exit 3; fi
docker image inspect "$IMG" >/dev/null 2>&1 || { echo "image $IMG missing (not building one)"; exit 4; }
docker rm "$NAME" >/dev/null 2>&1
docker run -d --name "$NAME" --gpus all --privileged --ipc=host -e HOST_UID=$(id -u):$(id -g) \
  -v my_volume:/data -v $HOME/fly-dvfs-grokbot:/code "$IMG" \
  bash -lc "bash /code/scripts/grokbot/campaign_static_recheck_des02.sh; nvidia-smi -rgc; nvidia-smi -rmc"
echo "launched $NAME on des02 ($IMG) $(date -Is)"
