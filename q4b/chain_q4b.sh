#!/bin/bash
# Runs on the apl18 host (setsid nohup). Waits until no container runs except the model download,
# no GPU compute process, and a non-smoke toggle run on apl18 has logged "toggle test end" (or q4b/TOGGLE_DONE exists), for 2 checks 60 s apart.
L=~/grokbot_logs/chain_q4b.log; exec >> "$L" 2>&1
echo "chain start $(date -Is)"
free_checks=0
while :; do
  busy=$(docker ps --format '{{.Names}}' | grep -v '^grokbot_dl_' | wc -l)
  apps=$(nvidia-smi --query-compute-apps=pid --format=csv,noheader | wc -l)
  ready=0; [ -f ~/fly-dvfs-grokbot/q4b/TOGGLE_DONE ] && ready=1
  for f in ~/fly-dvfs-grokbot/results_toggle/*/run.log; do case "$f" in */smoke_*) continue;; esac; grep -q "toggle test end" "$f" && ready=1; done
  if [ "$busy" = 0 ] && [ "$apps" = 0 ] && [ "$ready" = 1 ]; then free_checks=$((free_checks+1)); else free_checks=0; fi
  [ $free_checks -ge 2 ] && break
  sleep 60
done
echo "GPU free $(date -Is)"
host_reset() { docker run --rm --runtime=nvidia --gpus all --privileged dfvs:latest bash -c 'nvidia-smi -r; nvidia-smi -rgc; nvidia-smi -rmc; nvidia-smi -pm 1; nvidia-smi --query-gpu=power.limit,clocks.sm,clocks.mem --format=csv' || echo "host reset failed rc=$?"; }
host_reset
docker run --name grokbot_q4b_overhead --runtime=nvidia --gpus all --privileged=true --ipc=host --shm-size=24g \
  -e HOST_UID=$(id -u) -e HOST_GID=$(id -g) -v my_volume:/data -v ~/fly-dvfs-grokbot/q4b:/exp dfvs:latest bash /exp/run_overhead.sh
echo "overhead exit $? $(date -Is)"
host_reset
docker run --name grokbot_q4b_full --runtime=nvidia --gpus all --privileged=true --ipc=host --shm-size=24g \
  -e HOST_UID=$(id -u) -e HOST_GID=$(id -g) -v my_volume:/data -v ~/fly-dvfs-grokbot:/code dfvs:latest bash /code/q4b/run_campaign.sh
echo "campaign exit $? $(date -Is)"
docker run --rm --runtime=nvidia --gpus all --privileged dfvs:latest bash -c 'nvidia-smi -rgc; nvidia-smi -rmc; nvidia-smi -pl 600; nvidia-smi --query-gpu=power.limit,clocks.sm --format=csv'
echo "chain end $(date -Is)"
