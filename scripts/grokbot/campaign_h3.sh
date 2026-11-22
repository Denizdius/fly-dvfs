#!/bin/bash
# grokbot h3 campaign (apl18 RTX 5090). Runs INSIDE dfvs:latest as container grokbot_h3. Same methodology as campaign_ratio.sh.
# Per model (2B, 4B, 9B):
#   1. h3: dummy alpaca b64 (discarded), alpaca b8..256 o500
#   2. h3: dummy longbench b64, longbench b8..256 o500
#   3. observe-only baseline (ratio logger, no clock changes): alpaca/longbench b256 o2000 -> /code/ratio_logs/<m>/<ds>_b256_o2000
#   4. h3: alpaca/longbench b256 o2000
# 10 s idle between executions. Clocks/power limit are reset to default after every run (also on failure).
# Shapes: 1024 samples, gpu util 0.85, max-model-len alpaca 2048 (o500) / 4096 (o2000, standard h1 shape), longbench 14848.
# h3 capping starts only at the first vLLM scheduler step reported by the hook (FLYDVFS_START=hook); uncapped during model load.
# usage: campaign_h3.sh [SANITY]   SANITY=1 -> only h3 2B alpaca b64 into /code/h3_logs/sanity/
set -u
SANITY="${1:-0}"
SRC=/data/fly-dvfs; ROOT=/code/h3_logs; mkdir -p "$ROOT"
[ "$SANITY" = 1 ] && ROOT=/code/h3_logs/sanity && mkdir -p $ROOT
STATUS="$ROOT/campaign_status.txt"
exec > >(tee -a "$ROOT/campaign.log") 2>&1
echo "h3 campaign start $(date -Is) sanity=$SANITY"
mkdir -p /root/.cache/tokenpowerbench/longbench
cp /data/fly-dvfs-grokbot/cache/longbench/data.zip /root/.cache/tokenpowerbench/longbench/data.zip && sha256sum /root/.cache/tokenpowerbench/longbench/data.zip
set +u; source "$SRC/TokenPowerBench/.venv/bin/activate"; set -u
export PYTHONUNBUFFERED=1 CUDA_VISIBLE_DEVICES=0 PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True
mkdir -p /data/fly-dvfs-grokbot/work; cd /data/fly-dvfs-grokbot/work
DEFAULT_W=$(nvidia-smi --query-gpu=power.default_limit --format=csv,noheader,nounits | awk '{printf "%d", $1 + 0.5}')
reset_gpu() { nvidia-smi -rgc >/dev/null 2>&1; nvidia-smi -pl "$DEFAULT_W" >/dev/null 2>&1; nvidia-smi --query-gpu=power.limit,clocks.sm,clocks.mem --format=csv,noheader; }
fix_owner() { [ -n "${HOST_UID:-}" ] && chown -R "$HOST_UID" /code/h3_logs /code/ratio_logs 2>/dev/null; }
trap 'reset_gpu; fix_owner; echo "trap reset $(date -Is)"' EXIT
nvidia-smi --query-gpu=name,driver_version,power.limit,power.default_limit,clocks.sm,clocks.mem --format=csv | tee "$ROOT/gpu_start.csv"
declare -A MPATH=([2B]="$SRC/TokenPowerBench/Qwen3.5-2B" [4B]="$SRC/TokenPowerBench/Qwen/Qwen3.5-4B" [9B]="$SRC/TokenPowerBench/Qwen3.5-9B")
run_one() {  # arm(h3|base) model dataset batch out_tokens outname
  local arm=$1 m=$2 ds=$3 b=$4 o=$5 name=$6 ml=2048 rc=0 out
  [ "$ds" = alpaca ] && [ "$o" -gt 500 ] && ml=4096
  [ "$ds" = longbench ] && ml=14848
  if [ "$arm" = base ]; then out="/code/ratio_logs/$m/$name"; else out="$ROOT/$m/$name"; fi
  mkdir -p "$out"
  local cmd=(tokenpowerbench --model "${MPATH[$m]}" --dataset "$ds" --num-samples 1024 --batch-sizes "$b" --output-tokens "$o"
    --max-model-len "$ml" --tensor-parallel-size 1 --gpu-memory-utilization 0.85 --seed 42 --language-model-only
    --monitor gpu_only --save-gpu-usage --output-dir "$out/bench")
  if [ "$ds" = alpaca ]; then cmd+=(--dataset-path "$SRC/TokenPowerBench/alpaca.jsonl"); else cmd+=(--min-words 800 --max-words 6000); fi
  printf '%q ' "${cmd[@]}" > "$out/cmd.txt"
  reset_gpu > "$out/gpu_before.txt"
  echo "START $arm $m $name $(date -Is)" | tee -a "$STATUS"
  if [ "$arm" = base ]; then
    local sock=/tmp/grokbot_ratio.sock
    python /code/scripts/grokbot/ratio_logger.py "$sock" "$out" > "$out/logger.log" 2>&1 & local lp=$!
    sleep 2
    ( export PYTHONPATH=/code/snap_h2/flydvfs/hook FLYDVFS_HOOK_SOCK="$sock"; "${cmd[@]}" ) > "$out/run.log" 2>&1 || rc=$?
    kill -TERM $lp; wait $lp
  else
    ( export PYTHONPATH=/code/snap_h3; python -u -m flydvfs_h3 --out "$out" -- "${cmd[@]}" ) > "$out/run.log" 2>&1 || rc=$?
  fi
  reset_gpu > "$out/gpu_after.txt"
  echo "END $arm $m $name exit=$rc $(date -Is)" | tee -a "$STATUS"; fix_owner
  sleep 10   # rest: GPU idle between executions
}
if [ "$SANITY" = 1 ]; then run_one h3 2B alpaca 64 500 alpaca_b64; echo "sanity end $(date -Is)" | tee -a "$STATUS"; exit 0; fi
for m in 2B 4B 9B; do
  for ds in alpaca longbench; do
    run_one h3 $m $ds 64 500 dummy_${ds}_b64
    for b in 8 16 32 64 128 256; do run_one h3 $m $ds $b 500 ${ds}_b${b}; done
  done
  for ds in alpaca longbench; do run_one base $m $ds 256 2000 ${ds}_b256_o2000; done
  for ds in alpaca longbench; do run_one h3 $m $ds 256 2000 ${ds}_b256_o2000; done
done
echo "h3 campaign end $(date -Is)" | tee -a "$STATUS"
