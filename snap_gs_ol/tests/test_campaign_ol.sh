#!/bin/bash
# Dry run of scripts/gs/campaign_gs_ol.sh with stub nvidia-smi / python / sleep (no GPU, no vLLM). Run in a throwaway container with the
# repo mounted at /repo (it creates /code and /data): bash /repo/snap_gs_ol/tests/test_campaign_ol.sh
SRV=${1:-apl10}; set -u; unset BASH_ENV ENV   # the vLLM image runs a slow hardware scan at every bash start
[ -d /repo/snap_gs_ol ] && [ ! -e /code ] && [ ! -e /data ] || { echo "needs /repo and no /code, /data"; exit 2; }
mkdir -p /stub /code /data/fly-dvfs/TokenPowerBench/.venv/bin; touch /data/fly-dvfs/TokenPowerBench/.venv/bin/activate; cp -r /repo/snap_gs_ol /code/
mkdir -p /data/fly-dvfs/TokenPowerBench/Qwen3.5-2B; printf '#!/bin/bash\ncase "$*" in *compute-apps*) ;; *persistence_mode\ --format*|*=persistence_mode*) echo Enabled ;; *) echo 400 ;; esac\n' > /stub/nvidia-smi; printf '#!/bin/bash\nexit 0\n' > /stub/sleep
cat > /stub/python <<'P'
#!/bin/bash
[[ " $* " == *" -m flydvfs_gs "* ]] || exit 0
N=$(($(cat /n 2>/dev/null || echo 0)+1)); echo $N > /n; T=$((GS_KV_CACHE_BYTES/30000))
while [ $# -gt 0 ]; do [ "$1" = --shape ] && S=$2; shift; done
echo "$GS_VARIANT $S $GS_KV_CACHE_BYTES" >> /calls
[ "${CASE:-}" = differ ] && [ $N = 9 ] && T=$((T+1))
[ "${CASE:-}" = unpinned ] && [ $N = 3 ] || echo "reserved GiB memory for KV Cache as specified by kv_cache_memory_bytes config"
[ "${CASE:-}" = missing ] && [ $N = 2 ] || echo "GPU KV cache size: $(printf "%'d" $T) tokens"
P
chmod +x /stub/*; export PATH=/stub:$PATH; fail=0
go() {  # case, wanted exit, wanted runs, then one log version per rep
  local c=$1 want=$2 runs=$3 rc=0; shift 3; rm -rf /n /calls /code/gs_logs*
  for v in "$@"; do CASE=$c GS_LOG_VERSION=$v GS_VARIANTS="off f3 f3ol" bash /repo/scripts/gs/campaign_gs_ol.sh $SRV full 2B > /out 2>&1; rc=$?; [ $rc = 0 ] || break; done
  local n; n=$(wc -l < /calls); [ $rc = $want ] && [ $n = $runs ] && echo "PASS $c exit=$rc runs=$n" || { echo "FAIL $c exit=$rc (want $want) runs=$n (want $runs)"; tail -5 /out; fail=1; }
}
go ok 0 32 p1d_rep1 p1d_rep2
head -16 /calls; cut -f1-3 /code/gs_logs_${SRV}_p1d_kv.tsv | sort | uniq -c
go differ 6 9 p1d_rep1; grep ABORT /out
go unpinned 6 3 p1d_rep1; grep ABORT /out
go missing 6 2 p1d_rep1; grep ABORT /out
[ $fail = 0 ] && echo "campaign dry run OK"; exit $fail
