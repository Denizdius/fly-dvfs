#!/bin/bash
# grokbot: start the h6 (memory / back-off) container on this server (run on the host).
# usage: launch_h6.sh SERVER [sanity]
# Refuses to start if a GPU compute process or another running container is present.
SERVER="$1"; MODE="${2:-full}"
case "$SERVER" in apl18) IMG=dfvs:latest ;; des02) IMG=dvfs ;; apl11) IMG=dvfs:latest ;; *) echo "bad server"; exit 2 ;; esac
NAME=grokbot_h6; [[ "$MODE" == sanity* ]] && NAME=grokbot_h6_sanity
if [ -n "$(nvidia-smi --query-compute-apps=pid --format=csv,noheader)" ]; then echo "GPU busy, not launching"; exit 3; fi
if [ -n "$(docker ps -q)" ]; then echo "containers running, not launching:"; docker ps --format '{{.Names}} {{.Image}}'; exit 3; fi
docker rm -f "$NAME" >/dev/null 2>&1
docker run -d --name "$NAME" --gpus all --privileged --ipc=host -e HOST_UID=$(id -u):$(id -g) -v my_volume:/data -v $HOME/fly-dvfs-grokbot:/code "$IMG" \
  bash -lc "bash /code/scripts/grokbot/campaign_h6.sh $SERVER $MODE; nvidia-smi -rgc; nvidia-smi -rmc"
echo "launched $NAME on $SERVER ($IMG) $(date -Is)"
