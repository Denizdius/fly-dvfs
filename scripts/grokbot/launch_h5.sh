#!/bin/bash
# grokbot: start the h5 container on this server (run on the host). usage: launch_h5.sh SERVER [sanity]
# Refuses to start if a GPU compute process or another grokbot_* / experiment container is running.
SERVER="$1"; MODE="${2:-full}"
case "$SERVER" in apl18) IMG=dfvs:latest ;; des02) IMG=dvfs ;; apl11) IMG=dvfs:latest ;; apl21) IMG=fly-dvfs:latest ;; *) echo "bad server"; exit 2 ;; esac
NAME=grokbot_h5; [[ "$MODE" == sanity* ]] && NAME=grokbot_h5_sanity
XENV=(); TAILCMD="nvidia-smi -rgc; nvidia-smi -rmc"
if [ "$SERVER" = apl21 ]; then NAME=flydvfs_h5_apl21; [[ "$MODE" == sanity* ]] && NAME=flydvfs_h5_apl21_sanity; XENV=(-e CUDA_DEVICE_ORDER=PCI_BUS_ID -e CUDA_VISIBLE_DEVICES=0); TAILCMD="nvidia-smi -i 0 -rgc; nvidia-smi -i 0 -rmc"; fi
if [ -n "$(nvidia-smi --query-compute-apps=pid --format=csv,noheader)" ]; then echo "GPU busy, not launching"; exit 3; fi
if [ -n "$(docker ps -q)" ]; then echo "containers running, not launching:"; docker ps --format '{{.Names}} {{.Image}}'; exit 3; fi
docker rm -f "$NAME" >/dev/null 2>&1
# MIDRUN_EDIT_GUARD: run a per-run read-only copy of the campaign script (see scripts/grokbot/snapshot_campaign.sh)
source "$HOME/fly-dvfs-grokbot/scripts/grokbot/snapshot_campaign.sh"
CAM=$(snapshot_campaign scripts/grokbot/campaign_h5.sh "$NAME") || { echo "snapshot failed, not launching"; exit 5; }
docker run -d --name "$NAME" --gpus all --privileged --ipc=host -e HOST_UID=$(id -u):$(id -g) "${XENV[@]}" -v my_volume:/data -v $HOME/fly-dvfs-grokbot:/code "$IMG" \
  bash -lc "bash $CAM $SERVER $MODE; $TAILCMD"
echo "campaign snapshot: $CAM"
echo "launched $NAME on $SERVER ($IMG) $(date -Is)"
