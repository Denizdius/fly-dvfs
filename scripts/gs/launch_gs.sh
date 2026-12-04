#!/bin/bash
# start the gs container (run on the host). usage: launch_gs.sh SERVER [first|full|sanity] ["2B 4B 9B"]   SERVER = des02 | apl21 | apl10
# Refuses to start if the GPU we use has a compute process (des02: any GPU; apl21: GPU 0) or if ANY container is running.
# Existing images only (no build): des02 dvfs:latest, apl21 fly-dvfs:latest. Clocks are reset when the campaign ends.
SERVER="$1"; MODE="${2:-first}"; MODELS="${3:-2B}"
case "$SERVER" in
  des02) IMG=dvfs:latest; NAME=flydvfs_gs_des02; XENV=(); GSEL=""; TAILCMD="nvidia-smi -rgc; nvidia-smi -rmc" ;;
  apl21) IMG=fly-dvfs:latest; NAME=flydvfs_gs_apl21; XENV=(-e CUDA_DEVICE_ORDER=PCI_BUS_ID -e CUDA_VISIBLE_DEVICES=0); GSEL="-i 0"; TAILCMD="nvidia-smi -i 0 -rgc; nvidia-smi -i 0 -rmc" ;;
  apl10) IMG=fly-dvfs:latest; NAME=flydvfs_gs_apl10; XENV=(-e CUDA_DEVICE_ORDER=PCI_BUS_ID -e CUDA_VISIBLE_DEVICES=0); GSEL="-i 0"; TAILCMD="nvidia-smi -i 0 -rgc; nvidia-smi -i 0 -rmc" ;;   # apl10: 1 GPU, H100 NVL
  *) echo "bad server (des02 | apl21 | apl10)"; exit 2 ;;
esac
[ "$(hostname -s)" = "$SERVER" ] || { echo "run this on $SERVER (this is $(hostname -s))"; exit 2; }
NAME=${NAME}_${GS_LOG_VERSION:-v2}; [ "$MODE" != full ] && NAME=${NAME}_${MODE}
if [ -n "$(nvidia-smi $GSEL --query-compute-apps=pid --format=csv,noheader)" ]; then
  echo "GPU busy, not launching:"; nvidia-smi $GSEL --query-compute-apps=pid,process_name,used_memory --format=csv; exit 3
fi
if [ -n "$(docker ps -q)" ]; then
  # GS_ALLOW_IDLE_CONTAINERS=1 (apl10, Deniz t442u): an interactive container that holds no GPU compute process does not block; any GPU compute process still blocks (checked above).
  if [ "${GS_ALLOW_IDLE_CONTAINERS:-0}" = 1 ]; then echo "note: containers running, allowed by GS_ALLOW_IDLE_CONTAINERS=1 (no GPU compute process):"; docker ps --format '{{.Names}} {{.Image}} {{.Status}}'
  else echo "containers running, not launching:"; docker ps --format '{{.Names}} {{.Image}} {{.Status}}'; exit 3; fi
fi
docker image inspect "$IMG" >/dev/null 2>&1 || { echo "image $IMG missing (not building one)"; exit 4; }
docker rm "$NAME" >/dev/null 2>&1
# MIDRUN_EDIT_GUARD: run a per-run read-only copy of the campaign script (see scripts/grokbot/snapshot_campaign.sh)
source "$HOME/fly-dvfs-grokbot/scripts/grokbot/snapshot_campaign.sh"
CAM=$(snapshot_campaign scripts/gs/campaign_gs.sh "$NAME") || { echo "snapshot failed, not launching"; exit 5; }
GSCODE=$(snapshot_code snap_gs "$NAME") || { echo "code snapshot failed, not launching"; exit 5; }   # code review #1
docker run -d --name "$NAME" --gpus all --privileged --ipc=host -e HOST_UID=$(id -u):$(id -g) "${XENV[@]}" \
  -e GS_LOG_VERSION=${GS_LOG_VERSION:-v2} -e GS_VARIANTS="${GS_VARIANTS:-}" -e GS_CODE="$GSCODE" -v my_volume:/data -v $HOME/fly-dvfs-grokbot:/code "$IMG" \
  bash -lc "bash $CAM $SERVER $MODE \"$MODELS\"; $TAILCMD"
echo "campaign snapshot: $CAM"
echo "controller snapshot: $GSCODE"
echo "launched $NAME on $SERVER ($IMG, $MODE) $(date -Is)"
