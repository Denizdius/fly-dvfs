#!/bin/bash
# Host launcher for the apl21 mid static-cap campaign (95 85 75 65 only).
# Copy of launch_static_apl21.sh. Uses a separate container name so the
# finished 100/90/80/70/60 container can be inspected. Same image, volumes,
# GPU 0, and 2430 MHz override as the first campaign.
# usage: launch_static_apl21_mid.sh apl21 [REF_OVERRIDE_MHZ]
SERVER="$1"
OVERRIDE="${2:-}"
if [ "$SERVER" != apl21 ]; then
  echo "this launcher is apl21-only"; exit 2
fi
IMG=fly-dvfs:latest
NAME=flydvfs_static_apl21_mid
if [ -n "$(nvidia-smi --query-compute-apps=pid --format=csv,noheader)" ]; then
  echo "GPU busy, not launching"; nvidia-smi --query-compute-apps=pid,process_name,used_memory --format=csv; exit 3
fi
if [ -n "$(docker ps -q)" ]; then
  echo "containers running, not launching:"; docker ps --format '{{.Names}} {{.Image}}'; exit 3
fi
docker rm -f "$NAME" >/dev/null 2>&1
DOCKER_ENV=(-e HOST_UID=$(id -u):$(id -g) -e CAPS_OVERRIDE="95 85 75 65")
CAM_ARGS="$SERVER"
if [ -n "$OVERRIDE" ]; then
  DOCKER_ENV+=(-e FLYDVFS_REF_OVERRIDE_MHZ="$OVERRIDE")
  CAM_ARGS="$SERVER $OVERRIDE"
fi
# MIDRUN_EDIT_GUARD: run a per-run read-only copy of the campaign script (see scripts/grokbot/snapshot_campaign.sh)
source "$HOME/fly-dvfs-grokbot/scripts/grokbot/snapshot_campaign.sh"
CAM=$(snapshot_campaign scripts/grokbot/campaign_static_apl21_mid.sh "$NAME") || { echo "snapshot failed, not launching"; exit 5; }
docker run -d --name "$NAME" --gpus all --privileged --ipc=host \
  "${DOCKER_ENV[@]}" \
  -v my_volume:/data -v $HOME/fly-dvfs-grokbot:/code \
  "$IMG" \
  bash -lc "bash $CAM $CAM_ARGS; nvidia-smi -rgc; nvidia-smi -rmc"
echo "campaign snapshot: $CAM"
echo "launched $NAME on $SERVER ($IMG) caps=95 85 75 65 override=${OVERRIDE:-none} $(date -Is)"
