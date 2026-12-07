#!/bin/bash
# Phase 1e (Deniz 2026-12-07): rerun after the decode start fix of f3ol, 2B, alpaca_b256_o2000 and longbench_b64 x 3 reps, KV cache pinned as in phase 1d.
# apl10: off, f3, f3ol. apl21: f3ol only (compared with its phase 1d runs).
# usage (on the server): nohup bash scripts/gs/phase1e_apl.sh > gs_logs_<server>_phase1e_waiter.log 2>&1 &
# Waits for an idle GPU 0 (idle containers without a GPU process are allowed). Stops (never forces) if a launch is refused, the code
# changes or a campaign fails (exit 6 = KV cache size missing, not pinned or different; exit 3 = apl10 power limit not 400 W).
{
cd ~/fly-dvfs-grokbot || exit 2
H=$(hostname -s); case "$H" in apl10|apl21) ;; *) echo "run this on apl10 or apl21"; exit 2 ;; esac
code_sha() { cat $(find snap_gs_ol/flydvfs_gs -type f ! -path '*__pycache__*' | LC_ALL=C sort) scripts/gs/campaign_gs_ol.sh scripts/gs/launch_gs_ol.sh | sha256sum | cut -d' ' -f1; }
busy() { local p c; p=$(nvidia-smi -i 0 --query-compute-apps=pid --format=csv,noheader) && c=$(docker ps -q --filter name=flydvfs_) || return 0; [ -n "$p$c" ]; }   # a failed query counts as busy
wait_idle() { local n=0; while [ $n -lt 3 ]; do if busy; then n=0; sleep 60; else n=$((n+1)); sleep 10; fi; done; }
run() {  # log version, variants
  local NAME=flydvfs_gs_${H}_$1 rc
  wait_idle
  [ "$(code_sha)" = "$SHA0" ] || { echo "STOP before $1: code changed ($(code_sha)) $(date -Is)"; exit 4; }
  echo "launch $1 [$2] $(date -Is)"
  ( cd ~ && GS_ALLOW_IDLE_CONTAINERS=1 GS_LOG_VERSION=$1 GS_VARIANTS="$2" GS_SHAPES="alpaca_b256_o2000 longbench_b64" DATASETS="alpaca longbench" bash ~/fly-dvfs-grokbot/scripts/gs/launch_gs_ol.sh $H full "2B" ) \
    || { echo "STOP: launch of $NAME refused $(date -Is)"; exit 3; }
  sleep 5
  docker inspect "$NAME" >/dev/null 2>&1 || { echo "STOP: $NAME was not launched $(date -Is)"; exit 3; }
  while [ "$(docker inspect -f '{{.State.Running}}' "$NAME" 2>/dev/null)" = true ]; do sleep 30; done
  rc=$(docker inspect -f '{{.State.ExitCode}}' "$NAME"); echo "$1 exit $rc $(date -Is)"
  [ "$rc" = 0 ] || { echo "STOP: $1 failed, see gs_logs_${H}_$1/campaign_status.txt"; exit 5; }
}
SHA0=$(code_sha)
[ -s gs_logs_${H}_p1d_kv.tsv ] && [ -z "$(ls -d gs_logs_${H}_p1e_rep* 2>/dev/null)" ] || { echo "STOP: p1e logs already exist or no phase 1d KV sizes"; exit 2; }
echo "phase1e $H start, code_sha=$SHA0 $(date -Is)"
if [ "$H" = apl10 ]; then V=("off f3 f3ol" "f3 f3ol off" "f3ol off f3"); else V=(f3ol f3ol f3ol); fi
for i in 1 2 3; do run p1e_rep$i "${V[$((i-1))]}"; done
echo "phase1e $H end $(date -Is)"
exit
}
