#!/bin/bash
# grokbot: start grokbot_h3 (full h3 campaign) on apl18 when the GPU is free (no compute apps, no grokbot_* container) for 120 s.
free() { ! docker ps --format '{{.Names}}' | grep -q '^grokbot_' && [ -z "$(nvidia-smi --query-compute-apps=pid --format=csv,noheader)" ]; }
echo "chain start $(date -Is)"; docker ps --format '{{.Names}} {{.Image}} {{.Status}}'
while true; do
  if free; then sleep 120; if free; then
    echo "launch $(date -Is)"
    docker run -d --name grokbot_h3 --gpus all --privileged --ipc=host -e HOST_UID=$(id -u):$(id -g) -v my_volume:/data -v $HOME/fly-dvfs-grokbot:/code dfvs:latest \
      bash -lc "bash /code/scripts/grokbot/campaign_h3.sh"
    exit 0; fi; fi
  echo "busy $(date -Is)"; sleep 60
done
