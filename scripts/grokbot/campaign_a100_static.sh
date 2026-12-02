#!/bin/bash
# apl11 (A100 80GB) Qwen3.5-2B static SM-clock caps.
# Hook-gated, same method as des02 sustrel: unlocked through load and warm-up,
# then after the first scheduler step measure the sustained SM clock and lock
# FRAC x sustained (95 / 90 / 85 / 80). Compared later to the stored qwen35_2b baselines.
# Args match those baselines: 1024 samples, seed 42, gpu util 0.9, no --save-gpu-usage,
# max-model-len 2048 (alpaca o500) / 4096 (alpaca o2000) / 14848 (longbench).
# One rep. Output: /code/static_apl11/sustrel_<pct>/2B/<name>
set -u
SRC=/data/fly-dvfs
ROOT=/code/static_apl11
STATUS=$ROOT/campaign_status.txt
mkdir -p "$ROOT"
exec > >(tee -a "$ROOT/campaign.log") 2>&1
echo "a100 static campaign start $(date -Is)"
mkdir -p /root/.cache/tokenpowerbench/longbench
if [ -s /data/fly-dvfs-grokbot/cache/longbench/data.zip ]; then
  cp /data/fly-dvfs-grokbot/cache/longbench/data.zip /root/.cache/tokenpowerbench/longbench/data.zip
  sha256sum /root/.cache/tokenpowerbench/longbench/data.zip
fi
set +u; source "$SRC/TokenPowerBench/.venv/bin/activate"; set -u
export PYTHONUNBUFFERED=1 CUDA_VISIBLE_DEVICES=0 PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True
mkdir -p /data/fly-dvfs-grokbot/work; cd /data/fly-dvfs-grokbot/work
DEFAULT_W=$(nvidia-smi --query-gpu=power.default_limit --format=csv,noheader,nounits | awk '{printf "%d", $1 + 0.5}')
reset_gpu() { nvidia-smi -rgc >/dev/null 2>&1; nvidia-smi -rmc >/dev/null 2>&1; nvidia-smi -pl "$DEFAULT_W" >/dev/null 2>&1; nvidia-smi --query-gpu=power.limit,clocks.sm,clocks.mem --format=csv,noheader; }
trap 'reset_gpu; echo "trap reset $(date -Is)"' EXIT
nvidia-smi --query-gpu=name,driver_version,power.limit,power.default_limit,clocks.sm,clocks.max.sm --format=csv | tee "$ROOT/gpu_start.csv"

run_one() {  # frac root name dataset batch out_tokens max_model_len
  local frac=$1 root=$2 name=$3 ds=$4 b=$5 o=$6 ml=$7 rc=0
  local out="$root/$name" sock=/tmp/grokbot_a100_static.sock
  mkdir -p "$out/bench"
  local cmd=(tokenpowerbench --model "$SRC/TokenPowerBench/Qwen3.5-2B" --dataset "$ds"
    --num-samples 1024 --batch-sizes "$b" --output-tokens "$o" --max-model-len "$ml"
    --tensor-parallel-size 1 --gpu-memory-utilization 0.9 --seed 42 --language-model-only
    --monitor gpu_only --output-dir "$out/bench")
  if [ "$ds" = longbench ]; then cmd+=(--min-words 800 --max-words 6000); fi
  printf '%q ' "${cmd[@]}" > "$out/cmd.txt"; echo >> "$out/cmd.txt"
  reset_gpu > "$out/gpu_before.txt"
  echo "START sustrel_$frac $name $(date -Is)" | tee -a "$STATUS"
  python /code/scripts/grokbot/hook_cap_logger.py "$sock" "$out" "$frac" > "$out/logger.log" 2>&1 &
  local lp=$!
  sleep 2
  ( export PYTHONPATH=/code/snap_h2/flydvfs/hook FLYDVFS_HOOK_SOCK="$sock"; "${cmd[@]}" ) > "$out/run.log" 2>&1 || rc=$?
  kill -TERM $lp 2>/dev/null; wait $lp 2>/dev/null
  reset_gpu > "$out/gpu_after.txt"
  echo "END sustrel_$frac $name exit=$rc $(grep rows= "$out/logger_info.txt" 2>/dev/null) cap=[$(grep applied "$out/cap.txt" 2>/dev/null | cut -d' ' -f3-)] $(date -Is)" | tee -a "$STATUS"
  sleep 10
}

run_arm() {  # frac root
  local frac=$1 root=$2 ds b
  for ds in alpaca longbench; do
    if [ "$ds" = alpaca ]; then run_one "$frac" "$root" "dummy_${ds}_b64" "$ds" 64 500 2048
    else run_one "$frac" "$root" "dummy_${ds}_b64" "$ds" 64 500 14848; fi
    for b in 8 16 32 64 128 256; do
      if [ "$ds" = alpaca ]; then run_one "$frac" "$root" "${ds}_b${b}" "$ds" "$b" 500 2048
      else run_one "$frac" "$root" "${ds}_b${b}" "$ds" "$b" 500 14848; fi
    done
  done
  run_one "$frac" "$root" alpaca_b256_o2000 alpaca 256 2000 4096
  run_one "$frac" "$root" longbench_b256_o2000 longbench 256 2000 14848
}

for pct in 95 90 85 80; do
  frac=$(awk "BEGIN{printf \"%.2f\", $pct/100}")
  run_arm "$frac" "$ROOT/sustrel_$pct/2B"
done
echo "a100 static campaign end $(date -Is)" | tee -a "$STATUS"
