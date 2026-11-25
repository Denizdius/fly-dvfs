#!/bin/bash
# grokbot: start a Qwen3.5-9B h5 or h6 campaign on this server (run on the host).
# usage: launch_9b.sh SERVER VARIANT [sanity]
#   SERVER  = apl18 | apl11
#   VARIANT = h5 | h6
# Refuses to start if a GPU compute process or another running container is present.
SERVER="$1"; VARIANT="$2"; MODE="${3:-full}"
case "$SERVER" in apl18) IMG=dfvs:latest ;; apl11) IMG=dvfs:latest ;; *) echo "bad server"; exit 2 ;; esac
case "$VARIANT" in h5|h6) ;; *) echo "bad variant (h5|h6)"; exit 2 ;; esac
NAME=grokbot_${VARIANT}_9b; [[ "$MODE" == sanity* ]] && NAME=grokbot_${VARIANT}_9b_sanity
if [ -n "$(nvidia-smi --query-compute-apps=pid --format=csv,noheader)" ]; then echo "GPU busy, not launching"; exit 3; fi
if [ -n "$(docker ps -q)" ]; then echo "containers running, not launching:"; docker ps --format '{{.Names}} {{.Image}}'; exit 3; fi
docker rm -f "$NAME" >/dev/null 2>&1
docker run -d --name "$NAME" --gpus all --privileged --ipc=host -e HOST_UID=$(id -u):$(id -g) -v my_volume:/data -v $HOME/fly-dvfs-grokbot:/code "$IMG" \
  bash -lc "bash /code/scripts/grokbot/campaign_9b.sh $SERVER $VARIANT $MODE; nvidia-smi -rgc; nvidia-smi -rmc"
echo "launched $NAME on $SERVER ($IMG) variant=$VARIANT $(date -Is)"
