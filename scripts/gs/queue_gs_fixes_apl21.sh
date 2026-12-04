#!/bin/bash
# Waiter: starts the gs fix-variant campaign on apl21 GPU 0 once flydvfs_base_apl21 has exited and GPU 0 has no compute process.
# Does not stop or touch any container or process. Launch of the campaign goes through scripts/gs/launch_gs.sh (its own checks + snapshot).
set -u
REPO=$HOME/fly-dvfs-grokbot
LOG=$REPO/gs_logs_apl21_fixes/queue_waiter.log
WAIT_FOR=flydvfs_base_apl21
VER=fixes
VARIANTS="f1 f2 f3 f12"
mkdir -p "$(dirname "$LOG")"
say() { echo "$(date -Is) $*" >> "$LOG"; }
say "waiter start pid=$$ waiting for $WAIT_FOR to exit; then arms [$VARIANTS] apl21 full 2B"
while docker ps --format '{{.Names}}' | grep -qx "$WAIT_FOR"; do sleep 60; done
say "$WAIT_FOR is no longer running"
idle_since=0
while :; do
  apps=$(nvidia-smi -i 0 --query-compute-apps=pid --format=csv,noheader)
  if [ -z "$apps" ]; then
    [ "$idle_since" = 0 ] && idle_since=$(date +%s)
    [ $(( $(date +%s) - idle_since )) -ge 120 ] && break
  else
    idle_since=0
  fi
  sleep 30
done
say "GPU 0 idle for >= 120 s"
# pre-launch checks (logged)
{ echo "--- pre-launch checks"; hostname -s; date -Is; w; docker ps --format '{{.Names}} {{.Image}} {{.Status}}'
  nvidia-smi -i 0 --query-gpu=name,persistence_mode,clocks.sm,clocks.max.sm --format=csv
  nvidia-smi -i 0 --query-compute-apps=pid,process_name,used_memory --format=csv
  cd "$REPO" && git log -1 --format='%h %s'; ls -d "$REPO/gs_logs_apl21_$VER"/* 2>/dev/null
  docker ps -a --format '{{.Names}}' | grep -x "flydvfs_gs_apl21_$VER" && echo "NOTE: container flydvfs_gs_apl21_$VER already exists"; } >> "$LOG" 2>&1
if docker ps -a --format '{{.Names}} {{.Status}}' | grep -q "^flydvfs_gs_apl21_$VER Up"; then say "already running, not launching twice"; exit 0; fi
if [ -n "$(ls -A "$REPO/gs_logs_apl21_$VER" 2>/dev/null | grep -v queue_waiter.log)" ]; then say "log dir gs_logs_apl21_$VER not empty, not launching"; exit 0; fi
pm=$(nvidia-smi -i 0 --query-gpu=persistence_mode --format=csv,noheader)
say "persistence mode GPU 0: $pm"
cd "$REPO"
GS_LOG_VERSION=$VER GS_VARIANTS="$VARIANTS" GS_ALLOW_IDLE_CONTAINERS=1 bash scripts/gs/launch_gs.sh apl21 full 2B >> "$LOG" 2>&1
say "launch_gs.sh exit=$?"
