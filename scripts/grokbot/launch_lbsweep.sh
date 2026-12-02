#!/bin/bash
# grokbot: start the LongBench prefill-cap sweep container (run on the host). usage: launch_lbsweep.sh SERVER [full|sanity]   SERVER = des02 | apl21
# Refuses to start if the GPU we use has a compute process (des02: any GPU; apl21: GPU 0) or if ANY container is running. Existing images only.
SERVER="$1"; MODE="${2:-full}"; ARMSUF="${3:-}"
case "$SERVER" in
  des02) IMG=dvfs:latest; NAME=grokbot_lbsweep; XENV=(); GSEL=""; TAILCMD="nvidia-smi -rgc; nvidia-smi -rmc" ;;
  apl21) IMG=fly-dvfs:latest; NAME=flydvfs_lbsweep_apl21; XENV=(-e CUDA_DEVICE_ORDER=PCI_BUS_ID -e CUDA_VISIBLE_DEVICES=0); GSEL="-i 0"; TAILCMD="nvidia-smi -i 0 -rgc; nvidia-smi -i 0 -rmc" ;;
  *) echo "bad server (des02 | apl21)"; exit 2 ;;
esac
[ "$(hostname -s)" = "$SERVER" ] || { echo "run this on $SERVER (this is $(hostname -s))"; exit 2; }
[ "$MODE" = sanity ] && NAME=${NAME}_sanity
if [ -n "$(nvidia-smi $GSEL --query-compute-apps=pid --format=csv,noheader)" ]; then
  echo "GPU busy, not launching:"; nvidia-smi $GSEL --query-compute-apps=pid,process_name,used_memory --format=csv; exit 3
fi
if [ -n "$(docker ps -q)" ]; then echo "containers running, not launching:"; docker ps --format '{{.Names}} {{.Image}} {{.Status}}'; exit 3; fi
docker image inspect "$IMG" >/dev/null 2>&1 || { echo "image $IMG missing (not building one)"; exit 4; }
docker rm "$NAME" >/dev/null 2>&1
docker run -d --name "$NAME" --gpus all --privileged --ipc=host -e HOST_UID=$(id -u):$(id -g) "${XENV[@]}" \
  -v my_volume:/data -v $HOME/fly-dvfs-grokbot:/code "$IMG" \
  bash -lc "bash /code/scripts/grokbot/campaign_lbsweep.sh $SERVER $MODE $ARMSUF; $TAILCMD"
echo "launched $NAME on $SERVER ($IMG, $MODE) $(date -Is)"
