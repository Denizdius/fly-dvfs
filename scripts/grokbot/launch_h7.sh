#!/bin/bash
# grokbot: start the h7 container (run on the host). usage: launch_h7.sh SERVER [full|sanity]   SERVER = des02 | apl21
# Refuses to start if the GPU we use has a compute process (des02: any GPU; apl21: GPU 0) or if ANY container is running.
# Existing images only (no build): des02 dvfs:latest, apl21 fly-dvfs:latest. Clocks are reset when the campaign ends.
SERVER="$1"; MODE="${2:-full}"
case "$SERVER" in
  des02) IMG=dvfs:latest; NAME=grokbot_h7; XENV=(); GSEL=""; TAILCMD="nvidia-smi -rgc; nvidia-smi -rmc" ;;
  apl21) IMG=fly-dvfs:latest; NAME=flydvfs_h7_apl21; XENV=(-e CUDA_DEVICE_ORDER=PCI_BUS_ID -e CUDA_VISIBLE_DEVICES=0); GSEL="-i 0"; TAILCMD="nvidia-smi -i 0 -rgc; nvidia-smi -i 0 -rmc" ;;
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
  bash -lc "bash /code/scripts/grokbot/campaign_h7.sh $SERVER $MODE; $TAILCMD"
echo "launched $NAME on $SERVER ($IMG, $MODE) $(date -Is)"
