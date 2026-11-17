#!/bin/bash
# grokbot: Deniz 19:06 rule (1 rep, no baseline reruns): stop grokbot_g1 when it reaches rep 2, then reset the GPU.
S=/var/lib/docker/volumes/my_volume/_data/fly-dvfs-grokbot/trial_results/grokbot_g1/campaign_status.txt
while docker ps --format '{{.Names}}' | grep -qx grokbot_g1; do
  if docker exec grokbot_g1 grep -q "START rep=2" /data/fly-dvfs-grokbot/trial_results/grokbot_g1/campaign_status.txt 2>/dev/null; then
    docker stop -t 5 grokbot_g1; break
  fi
  sleep 3
done
docker run --rm --gpus all --privileged dvfs bash -c 'nvidia-smi -rgc; nvidia-smi -rmc; nvidia-smi -pl 285; nvidia-smi --query-gpu=power.limit,clocks.sm,pstate --format=csv' > /tmp/grokbot_g1_reset.log 2>&1
echo "g1 stopped/reset $(date)" >> /tmp/grokbot_g1_reset.log
