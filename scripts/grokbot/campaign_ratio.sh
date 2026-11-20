#!/bin/bash
# grokbot ratio campaign (observe only, apl18 RTX 5090, runs INSIDE dfvs:latest as container grokbot_ratio).
# Logs every vLLM scheduler step (snap_h2 hook) -> prefill ratio = (total - decode_seqs) / total; NVML 100 ms.
# Order: per model (2B, 4B, 9B): dummy alpaca b64, alpaca b8..256, dummy longbench b64, longbench b8..256. 10 s idle between executions.
# No clock / power changes, no flydvfs controller. Standard o500 shapes (alpaca max-model-len 2048, longbench 14848), 1024 samples, gpu util 0.85.
# Output: /code/ratio_logs/<model>/<dataset>_b<batch>/ (dummy -> /code/ratio_logs/<model>/dummy_<dataset>_b64/)
set -u
SRC=/data/fly-dvfs; ROOT=/code/ratio_logs; mkdir -p "$ROOT"
STATUS="$ROOT/campaign_status.txt"
exec > >(tee -a "$ROOT/campaign.log") 2>&1
echo "ratio campaign start $(date -Is)"
mkdir -p /root/.cache/tokenpowerbench/longbench
cp /data/fly-dvfs-grokbot/cache/longbench/data.zip /root/.cache/tokenpowerbench/longbench/data.zip && sha256sum /root/.cache/tokenpowerbench/longbench/data.zip
set +u; source "$SRC/TokenPowerBench/.venv/bin/activate"; set -u
export PYTHONUNBUFFERED=1 CUDA_VISIBLE_DEVICES=0 PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True
mkdir -p /data/fly-dvfs-grokbot/work; cd /data/fly-dvfs-grokbot/work
nvidia-smi --query-gpu=name,driver_version,power.limit,power.default_limit,clocks.sm,clocks.mem --format=csv | tee "$ROOT/gpu_start.csv"
declare -A MPATH=([2B]="$SRC/TokenPowerBench/Qwen3.5-2B" [4B]="$SRC/TokenPowerBench/Qwen/Qwen3.5-4B" [9B]="$SRC/TokenPowerBench/Qwen3.5-9B")
run_one() {  # model dataset batch outname
  local m=$1 ds=$2 b=$3 name=$4 ml=2048 rc=0
  [ "$ds" = longbench ] && ml=14848
  local out="$ROOT/$m/$name"; mkdir -p "$out"
  local cmd=(tokenpowerbench --model "${MPATH[$m]}" --dataset "$ds" --num-samples 1024 --batch-sizes "$b" --output-tokens 500
    --max-model-len "$ml" --tensor-parallel-size 1 --gpu-memory-utilization 0.85 --seed 42 --language-model-only
    --monitor gpu_only --save-gpu-usage --output-dir "$out/bench")
  if [ "$ds" = alpaca ]; then cmd+=(--dataset-path "$SRC/TokenPowerBench/alpaca.jsonl"); else cmd+=(--min-words 800 --max-words 6000); fi
  echo "START $m $name $(date -Is)" | tee -a "$STATUS"
  local sock=/tmp/grokbot_ratio.sock
  python /code/scripts/grokbot/ratio_logger.py "$sock" "$out" > "$out/logger.log" 2>&1 & local lp=$!
  sleep 2
  printf '%q ' "${cmd[@]}" > "$out/cmd.txt"
  ( export PYTHONPATH=/code/snap_h2/flydvfs/hook FLYDVFS_HOOK_SOCK="$sock"; "${cmd[@]}" ) > "$out/run.log" 2>&1 || rc=$?
  kill -TERM $lp; wait $lp
  echo "END $m $name exit=$rc rows=$(grep rows= "$out/logger_info.txt" 2>/dev/null) $(date -Is)" | tee -a "$STATUS"
  sleep 10   # rest: GPU idle between executions
}
for m in 2B 4B 9B; do
  for ds in alpaca longbench; do
    run_one $m $ds 64 dummy_${ds}_b64
    for b in 8 16 32 64 128 256; do run_one $m $ds $b ${ds}_b${b}; done
  done
done
nvidia-smi --query-gpu=power.limit,clocks.sm,clocks.mem --format=csv | tee "$ROOT/gpu_end.csv"
echo "ratio campaign end $(date -Is)" | tee -a "$STATUS"
