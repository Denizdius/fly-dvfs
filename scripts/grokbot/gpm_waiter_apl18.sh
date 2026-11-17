#!/bin/bash
# grokbot: start campaign gpm on apl18 only when no grokbot_h1* (or other grokbot_*) container runs, GPU idle, stable for 120 s.
# Gives up at 23:59 the same day. Log: /tmp/grokbot_gpm_waiter.log
free() { ! docker ps --format '{{.Names}}' | grep -q '^grokbot_' && [ -z "$(nvidia-smi --query-compute-apps=pid --format=csv,noheader)" ]; }
end=$(date -d '23:59' +%s)
while [ $(date +%s) -lt $end ]; do
  if free; then sleep 120; if free; then
    echo "start $(date)"
    docker run -d --name grokbot_gpm --gpus all --privileged --ipc=host -e SKIP_WARMUP=1 -v my_volume:/data -v $HOME/fly-dvfs-grokbot:/code dfvs:latest bash -lc "bash /code/scripts/grokbot/campaign_gpm.sh gpm /code/scripts/grokbot/arms_gpm.txt /code/scripts/grokbot/cases_gpm.txt 1"
    exit 0; fi; fi
  sleep 20
done
echo "gave up $(date)"
