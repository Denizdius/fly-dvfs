#!/bin/bash
# Host launcher for the baseline campaign (uncapped -> h5 -> static sweep). usage: launch_baselines.sh SERVER "MODELS" [REF_OVERRIDE_MHZ]
# SERVER = apl21 | apl10. Container: flydvfs_base_<server>. Existing image fly-dvfs:latest only (never builds).
# Refuses to start if GPU 0 has a compute process, or if a container is running, unless BASE_ALLOW_IDLE_CONTAINERS=1
# (then only containers without any GPU compute process are tolerated; they are never touched).
# Runs a per-run read-only snapshot of the campaign script (MIDRUN_EDIT_GUARD).
SERVER="$1"; MODELS="${2:-2B}"; OVERRIDE="${3:-}"
case "$SERVER" in
  apl21) IMG=fly-dvfs:latest; DEFREF=2430 ;;
  apl10) IMG=fly-dvfs:latest; DEFREF=1785 ;;
  *) echo "bad server (apl21 | apl10)"; exit 2 ;;
esac
[ -n "$OVERRIDE" ] || OVERRIDE=$DEFREF
NAME=flydvfs_base_$SERVER
[ "$(hostname -s)" = "$SERVER" ] || { echo "run this on $SERVER (this is $(hostname -s))"; exit 2; }
if [ -n "$(nvidia-smi -i 0 --query-compute-apps=pid --format=csv,noheader)" ]; then
  echo "GPU 0 busy, not launching:"; nvidia-smi -i 0 --query-compute-apps=pid,process_name,used_memory --format=csv; exit 3
fi
if [ -n "$(docker ps -q)" ]; then
  if [ "${BASE_ALLOW_IDLE_CONTAINERS:-0}" = 1 ] && [ -z "$(nvidia-smi --query-compute-apps=pid --format=csv,noheader)" ]; then
    echo "note: containers running, allowed by BASE_ALLOW_IDLE_CONTAINERS=1 (no GPU compute process on any GPU):"; docker ps --format '{{.Names}} {{.Image}} {{.Status}}'
  else echo "containers running, not launching:"; docker ps --format '{{.Names}} {{.Image}} {{.Status}}'; exit 3; fi
fi
docker image inspect "$IMG" >/dev/null 2>&1 || { echo "image $IMG missing (not building one)"; exit 4; }
if [ "$(docker inspect -f '{{.State.Running}}' "$NAME" 2>/dev/null)" = true ]; then echo "$NAME already running, not launching"; exit 3; fi
docker rm "$NAME" >/dev/null 2>&1
source "$HOME/fly-dvfs-grokbot/scripts/grokbot/snapshot_campaign.sh"
CAM=$(snapshot_campaign scripts/grokbot/campaign_baselines.sh "$NAME") || { echo "snapshot failed, not launching"; exit 5; }
docker run -d --name "$NAME" --gpus all --privileged --ipc=host -e HOST_UID=$(id -u):$(id -g) \
  -e CUDA_DEVICE_ORDER=PCI_BUS_ID -e CUDA_VISIBLE_DEVICES=0 \
  ${PHASES:+-e PHASES="$PHASES"} ${STATIC_CAPS:+-e STATIC_CAPS="$STATIC_CAPS"} \
  -v my_volume:/data -v $HOME/fly-dvfs-grokbot:/code "$IMG" \
  bash -lc "bash $CAM $SERVER \"$MODELS\" $OVERRIDE; nvidia-smi -i 0 -rgc; nvidia-smi -i 0 -rmc"
echo "campaign snapshot: $CAM"
echo "launched $NAME on $SERVER ($IMG) models=[$MODELS] ref=$OVERRIDE $(date -Is)"
