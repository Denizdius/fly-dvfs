#!/bin/bash
# One measurement on apl18. Qwen3 2B longbench batch 256, 2000 output tokens,
# locked at 0.90 and at 0.85 of the sustained clock measured in that run.
# A discarded warmup run compiles the kernels first so both locks see a warm GPU.
# Writes /code/ctxsplit_logs only. Does not touch ratio_logs or h4_logs.
# usage: ctxsplit_longbench.sh
set -u
SRC=/data/fly-dvfs; ROOT=/code/ctxsplit_logs; mkdir -p "$ROOT"
STATUS="$ROOT/campaign_status.txt"
exec > >(tee -a "$ROOT/campaign.log") 2>&1
echo "ctxsplit start $(date -Is)"
mkdir -p /root/.cache/tokenpowerbench/longbench
cp /data/fly-dvfs-grokbot/cache/longbench/data.zip /root/.cache/tokenpowerbench/longbench/data.zip && sha256sum /root/.cache/tokenpowerbench/longbench/data.zip
set +u; source "$SRC/TokenPowerBench/.venv/bin/activate"; set -u
export PYTHONUNBUFFERED=1 CUDA_VISIBLE_DEVICES=0 PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True
mkdir -p /data/fly-dvfs-grokbot/work; cd /data/fly-dvfs-grokbot/work
DEFAULT_W=$(nvidia-smi --query-gpu=power.default_limit --format=csv,noheader,nounits | awk '{printf "%d", $1 + 0.5}')
reset_gpu() { nvidia-smi -rgc >/dev/null 2>&1; nvidia-smi -pl "$DEFAULT_W" >/dev/null 2>&1; nvidia-smi --query-gpu=power.limit,clocks.sm,clocks.mem --format=csv,noheader; }
fix_owner() { [ -n "${HOST_UID:-}" ] && chown -R "$HOST_UID" /code/ctxsplit_logs 2>/dev/null; }
trap 'reset_gpu; fix_owner; echo "trap reset $(date -Is)"' EXIT
nvidia-smi --query-gpu=name,driver_version,power.limit,power.default_limit,clocks.sm,clocks.mem --format=csv | tee "$ROOT/gpu_start.csv"
MODEL="$SRC/TokenPowerBench/Qwen3.5-2B"
run_one() {  # frac batch out_tokens name
  local frac=$1 b=$2 o=$3 name=$4 rc=0 sock=/tmp/grokbot_ctxsplit.sock
  local out="$ROOT/2B/$name"
  mkdir -p "$out"
  local cmd=(tokenpowerbench --model "$MODEL" --dataset longbench --num-samples 1024 --batch-sizes "$b" --output-tokens "$o"
    --max-model-len 14848 --tensor-parallel-size 1 --gpu-memory-utilization 0.85 --seed 42 --language-model-only
    --monitor gpu_only --save-gpu-usage --output-dir "$out/bench" --min-words 800 --max-words 6000)
  printf '%q ' "${cmd[@]}" > "$out/cmd.txt"
  echo "$frac" > "$out/frac.txt"
  reset_gpu > "$out/gpu_before.txt"
  echo "START frac=$frac $name $(date -Is)" | tee -a "$STATUS"
  python /code/scripts/grokbot/hook_cap_logger.py "$sock" "$out" "$frac" > "$out/logger.log" 2>&1 & local lp=$!
  sleep 2
  ( export PYTHONPATH=/code/snap_h4/flydvfs_h4/hook FLYDVFS_HOOK_SOCK="$sock"; "${cmd[@]}" ) > "$out/run.log" 2>&1 || rc=$?
  kill -TERM $lp; wait $lp
  reset_gpu > "$out/gpu_after.txt"
  echo "END frac=$frac $name exit=$rc $(grep rows= "$out/logger_info.txt" 2>/dev/null) cap=[$(grep applied "$out/cap.txt" 2>/dev/null | cut -d' ' -f3-)] $(date -Is)" | tee -a "$STATUS"
  fix_owner
  sleep 10
}
run_one 1.0 64 500 dummy_longbench_b64
run_one 0.90 256 2000 longbench_b256_o2000_f90
run_one 0.85 256 2000 longbench_b256_o2000_f85
echo "ctxsplit end $(date -Is)" | tee -a "$STATUS"
