#!/bin/bash
# grokbot: start the phase-oracle container on apl21 (run on the host). usage: launch_po_apl21.sh [full|sanity]
# Refuses to start if a GPU compute process or ANY container is running. Uses the existing fly-dvfs:latest image (== dvfs:latest).
# apl21 has two GPUs: the container sees both but campaign_po_apl21.sh only uses and resets GPU 0.
MODE="${1:-full}"; IMG=fly-dvfs:latest
NAME=flydvfs_po_apl21; [ "$MODE" = sanity ] && NAME=flydvfs_po_apl21_sanity
[ "$(hostname -s)" = apl21 ] || { echo "apl21 only"; exit 2; }
if [ -n "$(nvidia-smi --query-compute-apps=pid --format=csv,noheader)" ]; then echo "GPU busy, not launching"; exit 3; fi
if [ -n "$(docker ps -q)" ]; then echo "containers running, not launching:"; docker ps --format '{{.Names}} {{.Image}}'; exit 3; fi
docker rm -f "$NAME" >/dev/null 2>&1
docker run -d --name "$NAME" --gpus all --privileged --ipc=host -e HOST_UID=$(id -u):$(id -g) -e CUDA_DEVICE_ORDER=PCI_BUS_ID -e CUDA_VISIBLE_DEVICES=0 \
  -v my_volume:/data -v $HOME/fly-dvfs-grokbot:/code "$IMG" \
  bash -lc "bash /code/scripts/grokbot/campaign_po_apl21.sh $MODE; nvidia-smi -i 0 -rgc; nvidia-smi -i 0 -rmc"
echo "launched $NAME on apl21 ($IMG) $(date -Is)"
