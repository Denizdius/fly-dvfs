#!/bin/bash
# apl21 chain: wait for Test 1 (flydvfs_static_apl21) to exit, then Test 2 CUPTI vector add on GPU 0.
set -u
F=~/fly-dvfs-grokbot
T=$F/cupti_vectoradd_test; TAG=apl21_rtxpro6000; RES=$T/uftrace_results/$TAG; LOG=$RES/chain.log
CTR=flydvfs_cupti_apl21
log(){ echo "[$(date '+%F %T %Z')] $*" | tee -a "$LOG"; }
log "chain start pid $$; waiting for flydvfs_static_apl21"
while [ "$(docker inspect -f '{{.State.Running}}' flydvfs_static_apl21 2>/dev/null)" = true ]; do sleep 60; done
log "static campaign container exit=$(docker inspect -f '{{.State.ExitCode}}' flydvfs_static_apl21 2>/dev/null)"
sleep 10
docker rm -f $CTR >/dev/null 2>&1
docker run -d --name $CTR --privileged --gpus all --ipc=host \
  -e CUDA_DEVICE_ORDER=PCI_BUS_ID -e CUDA_VISIBLE_DEVICES=0 \
  -v $T:/work -v $RES:/r -v $T/_scratch_apl21:/s fly-dvfs:latest sleep infinity >>"$LOG" 2>&1
log "container $CTR up; building (commit $(git -C $F log -1 --format=%h -- cupti_vectoradd_test/uftrace/src))"
docker exec $CTR bash /work/uftrace/scripts/build.sh /work/uftrace/bin/$TAG > $RES/build.log 2>&1 || { log "BUILD FAILED"; exit 2; }
docker exec $CTR bash -c 'nvidia-smi -L; python3 -c "print(1)"' >> "$LOG" 2>&1
WATCH=$RES/smi_watch.csv
echo "timestamp,index,power.draw,utilization.gpu,clocks.sm,memory.used" > "$WATCH"
( while [ -f $RES/chain.pid ]; do nvidia-smi --query-gpu=index,power.draw,utilization.gpu,clocks.sm,memory.used --format=csv,noheader,nounits | sed "s/^/$(date '+%F %T'),/" >> "$WATCH"; sleep 2; done ) &
RGC_IMG=fly-dvfs:latest bash $T/uftrace/scripts/run_apl21.sh $CTR $TAG native_plain,cupti_plain,onoff_plain
rc=$?
log "runner exit rc=$rc"
rm -f $RES/chain.pid
docker stop -t 10 $CTR >>"$LOG" 2>&1
log "chain done"
