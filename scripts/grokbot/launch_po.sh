#!/bin/bash
# grokbot: start the phase-oracle container on des02 (run on the host). usage: launch_po.sh [full|sanity]
# Refuses to start if a GPU compute process or any container is running. Uses the existing dvfs:latest image.
MODE="${1:-full}"; IMG=dvfs:latest
NAME=grokbot_po; [ "$MODE" = sanity ] && NAME=grokbot_po_sanity
[ "$(hostname -s)" = des02 ] || { echo "des02 only"; exit 2; }
if [ -n "$(nvidia-smi --query-compute-apps=pid --format=csv,noheader)" ]; then echo "GPU busy, not launching"; exit 3; fi
if [ -n "$(docker ps -q)" ]; then echo "containers running, not launching:"; docker ps --format '{{.Names}} {{.Image}}'; exit 3; fi
docker rm -f "$NAME" >/dev/null 2>&1
docker run -d --name "$NAME" --gpus all --privileged --ipc=host -e HOST_UID=$(id -u):$(id -g) -v my_volume:/data -v $HOME/fly-dvfs-grokbot:/code "$IMG" \
  bash -lc "bash /code/scripts/grokbot/campaign_po.sh $MODE; nvidia-smi -rgc; nvidia-smi -rmc"
echo "launched $NAME on des02 ($IMG) $(date -Is)"
