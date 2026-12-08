#!/bin/bash
# Copy of launch_gs.sh for Phase 1d: runs campaign_gs_ol.sh with the snap_gs_ol controller and keeps the campaign's exit code.
# start the gs container (run on the host). usage: launch_gs.sh SERVER [first|full|sanity] ["2B 4B 9B"]   SERVER = des02 | apl21 | apl10
# Refuses to start if the GPU we use has a compute process (des02: any GPU; apl21: GPU 0) or if ANY container is running.
# Existing images only (no build): des02 dvfs:latest, apl21 fly-dvfs:latest. Clocks are reset when the campaign ends.
SERVER="$1"; MODE="${2:-first}"; MODELS="${3:-2B}"
case "$SERVER" in
  des02) IMG=dvfs:latest; NAME=flydvfs_gs_des02; XENV=(); GSEL=""; TAILCMD="nvidia-smi -rgc; nvidia-smi -rmc" ;;
  apl21) IMG=fly-dvfs:latest; NAME=flydvfs_gs_apl21; XENV=(-e CUDA_DEVICE_ORDER=PCI_BUS_ID -e CUDA_VISIBLE_DEVICES=0); GSEL="-i 0"; TAILCMD="nvidia-smi -i 0 -rgc; nvidia-smi -i 0 -rmc" ;;
  apl10) IMG=fly-dvfs:latest; NAME=flydvfs_gs_apl10; XENV=(-e CUDA_DEVICE_ORDER=PCI_BUS_ID -e CUDA_VISIBLE_DEVICES=0); GSEL="-i 0"; TAILCMD="nvidia-smi -i 0 -rgc; nvidia-smi -i 0 -rmc" ;;   # apl10: 1 GPU, H100 NVL
  apl18) IMG=dfvs:latest; NAME=flydvfs_gs_apl18; XENV=(-e CUDA_DEVICE_ORDER=PCI_BUS_ID -e CUDA_VISIBLE_DEVICES=0); GSEL="-i 0"; TAILCMD="nvidia-smi -i 0 -rgc; nvidia-smi -i 0 -rmc" ;;   # apl18: 1 GPU, RTX 5090 (shared login host)
  *) echo "bad server (des02 | apl21 | apl10 | apl18)"; exit 2 ;;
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
# Code root = the checkout this launcher lives in (scripts/gs/ -> repo root), so another checkout launches its own code.
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
source "$REPO/scripts/grokbot/snapshot_campaign.sh"
CAM=$(snapshot_campaign scripts/gs/campaign_gs_ol.sh "$NAME") || { echo "snapshot failed, not launching"; exit 5; }
# The controller package is frozen too: a per-run read-only copy of snap_gs next to the campaign snapshot, so edits to
# snap_gs during a campaign cannot change the code that later arms import (review #1). Repo commit + dirty flag go to the run.
# GS_PKG (default snap_gs_ol): controller package to freeze. f135sol / f135bol live in snap_gs (GS_PKG=snap_gs), f3ol in snap_gs_ol.
GS_PKG="${GS_PKG:-snap_gs_ol}"; case "$GS_PKG" in snap_gs|snap_gs_ol) ;; *) echo "bad GS_PKG $GS_PKG"; exit 2 ;; esac
CODE_REL="campaign_snapshots/$NAME/$(basename "$CAM" .sh)_$GS_PKG"
( cd "$REPO" && cp -r "$GS_PKG" "$CODE_REL" && find "$CODE_REL" -name __pycache__ -prune -exec rm -rf {} + && chmod -R a-w "$CODE_REL" ) \
  || { echo "controller snapshot failed, not launching"; exit 5; }
REPO_COMMIT=$(cd "$REPO" && git rev-parse HEAD 2>/dev/null)
[ -n "$(cd "$REPO" && git status --porcelain --untracked-files=no -- "$GS_PKG" scripts/gs/campaign_gs_ol.sh scripts/gs/launch_gs_ol.sh 2>/dev/null)" ] && REPO_COMMIT="$REPO_COMMIT+dirty"
docker run -d --name "$NAME" --gpus all --privileged --ipc=host -e HOST_UID=$(id -u):$(id -g) "${XENV[@]}" \
  -e GS_LOG_VERSION=${GS_LOG_VERSION:-v2} -e GS_VARIANTS="${GS_VARIANTS:-}" -e GS_SHAPES="${GS_SHAPES:-}" -e DATASETS="${DATASETS:-alpaca longbench ruler}" -e GS_CODE_DIR="/code/$CODE_REL" -e GS_REPO_COMMIT="$REPO_COMMIT" -v my_volume:/data -v $REPO:/code "$IMG" \
  bash -lc "bash $CAM $SERVER $MODE \"$MODELS\"; rc=\$?; $TAILCMD; exit \$rc"
echo "campaign snapshot: $CAM"
echo "controller snapshot: /code/$CODE_REL (repo $REPO_COMMIT)"
echo "launched $NAME on $SERVER ($IMG, $MODE) $(date -Is)"
