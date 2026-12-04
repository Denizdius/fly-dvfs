#!/bin/bash
# grokbot: start the static-cap v2 container on this server (run on the host).
# usage: launch_static_v2.sh SERVER [REF_OVERRIDE_MHZ]
# Optional REF_OVERRIDE_MHZ is passed through as FLYDVFS_REF_OVERRIDE_MHZ so the
# campaign can use it as the cap reference while still logging the busy probe.
# Static caps are a percentage of the card's catalog max SM clock
# (nvmlDeviceGetMaxClockInfo(SM)); pass that value here. The dynamic system
# (h5) uses the sustained clock, not this override.
# Refuses to start if a GPU compute process or another running container is present.
SERVER="$1"
OVERRIDE="${2:-}"
case "$SERVER" in
  apl18) IMG=dfvs:latest ;;
  des02) IMG=dvfs:latest ;;
  apl11) IMG=dvfs:latest ;;
  apl21) IMG=fly-dvfs:latest ;;
  *) echo "bad server"; exit 2 ;;
esac
NAME=flydvfs_static_apl21
if [ -n "$(nvidia-smi --query-compute-apps=pid --format=csv,noheader)" ]; then
  echo "GPU busy, not launching"; nvidia-smi --query-compute-apps=pid,process_name,used_memory --format=csv; exit 3
fi
if [ -n "$(docker ps -q)" ]; then
  echo "containers running, not launching:"; docker ps --format '{{.Names}} {{.Image}}'; exit 3
fi
docker rm -f "$NAME" >/dev/null 2>&1
DOCKER_ENV=(-e HOST_UID=$(id -u):$(id -g))
CAM_ARGS="$SERVER"
if [ -n "$OVERRIDE" ]; then
  DOCKER_ENV+=(-e FLYDVFS_REF_OVERRIDE_MHZ="$OVERRIDE")
  CAM_ARGS="$SERVER $OVERRIDE"
fi
# MIDRUN_EDIT_GUARD: run a per-run read-only copy of the campaign script (see scripts/grokbot/snapshot_campaign.sh)
source "$HOME/fly-dvfs-grokbot/scripts/grokbot/snapshot_campaign.sh"
CAM=$(snapshot_campaign scripts/grokbot/campaign_static_apl21.sh "$NAME") || { echo "snapshot failed, not launching"; exit 5; }
docker run -d --name "$NAME" --gpus all --privileged --ipc=host \
  "${DOCKER_ENV[@]}" \
  -v my_volume:/data -v $HOME/fly-dvfs-grokbot:/code \
  "$IMG" \
  bash -lc "bash $CAM $CAM_ARGS; nvidia-smi -rgc; nvidia-smi -rmc"
echo "campaign snapshot: $CAM"
echo "launched $NAME on $SERVER ($IMG) override=${OVERRIDE:-none} $(date -Is)"
