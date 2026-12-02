#!/bin/bash
# apl11 (A100) Qwen3.5-2B with the home flydvfs_h4 package (mounted at /opt/pkg/flydvfs_h4).
# Same workload as the stored baselines and the static 95/90/85/80 caps.
# One rep. Output: /code/h4_logs_apl11/2B/<name>
set -u
SRC=/data/fly-dvfs
ROOT=/code/h4_logs_apl11
STATUS=$ROOT/campaign_status.txt
mkdir -p "$ROOT"
exec > >(tee -a "$ROOT/campaign.log") 2>&1
echo "a100 h4 campaign start $(date -Is)"
mkdir -p /root/.cache/tokenpowerbench/longbench
if [ -s /data/fly-dvfs-grokbot/cache/longbench/data.zip ]; then
  cp /data/fly-dvfs-grokbot/cache/longbench/data.zip /root/.cache/tokenpowerbench/longbench/data.zip
fi
set +u; source "$SRC/TokenPowerBench/.venv/bin/activate"; set -u
export PYTHONUNBUFFERED=1 CUDA_VISIBLE_DEVICES=0 PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True
export PYTHONPATH=/opt/pkg${PYTHONPATH:+:$PYTHONPATH}
mkdir -p /data/fly-dvfs-grokbot/work; cd /data/fly-dvfs-grokbot/work
python -c 'import flydvfs_h4,inspect; print(flydvfs_h4.__file__)'
DEFAULT_W=$(nvidia-smi --query-gpu=power.default_limit --format=csv,noheader,nounits | awk '{printf "%d", $1 + 0.5}')
reset_gpu() { nvidia-smi -rgc >/dev/null 2>&1; nvidia-smi -rmc >/dev/null 2>&1; nvidia-smi -pl "$DEFAULT_W" >/dev/null 2>&1; nvidia-smi --query-gpu=power.limit,clocks.sm,clocks.mem --format=csv,noheader; }
trap 'reset_gpu; echo "trap reset $(date -Is)"' EXIT
nvidia-smi --query-gpu=name,driver_version,power.limit,power.default_limit,clocks.sm,clocks.max.sm --format=csv | tee "$ROOT/gpu_start.csv"

run_one() {  # name dataset batch out_tokens max_model_len
  local name=$1 ds=$2 b=$3 o=$4 ml=$5 rc=0
  local out="$ROOT/2B/$name"
  mkdir -p "$out/bench"
  local cmd=(tokenpowerbench --model "$SRC/TokenPowerBench/Qwen3.5-2B" --dataset "$ds"
    --num-samples 1024 --batch-sizes "$b" --output-tokens "$o" --max-model-len "$ml"
    --tensor-parallel-size 1 --gpu-memory-utilization 0.9 --seed 42 --language-model-only
    --monitor gpu_only --output-dir "$out/bench")
  if [ "$ds" = longbench ]; then cmd+=(--min-words 800 --max-words 6000); fi
  printf '%q ' "${cmd[@]}" > "$out/cmd.txt"; echo >> "$out/cmd.txt"
  reset_gpu > "$out/gpu_before.txt"
  echo "START h4 $name $(date -Is)" | tee -a "$STATUS"
  python -m flydvfs_h4 --out "$out" -- "${cmd[@]}" > "$out/run.log" 2>&1 || rc=$?
  reset_gpu > "$out/gpu_after.txt"
  echo "END h4 $name exit=$rc $(date -Is)" | tee -a "$STATUS"
  sleep 10
}

for ds in alpaca longbench; do
  if [ "$ds" = alpaca ]; then run_one "dummy_${ds}_b64" "$ds" 64 500 2048
  else run_one "dummy_${ds}_b64" "$ds" 64 500 14848; fi
  for b in 8 16 32 64 128 256; do
    if [ "$ds" = alpaca ]; then run_one "${ds}_b${b}" "$ds" "$b" 500 2048
    else run_one "${ds}_b${b}" "$ds" "$b" 500 14848; fi
  done
done
run_one alpaca_b256_o2000 alpaca 256 2000 4096
run_one longbench_b256_o2000 longbench 256 2000 14848
echo "a100 h4 campaign end $(date -Is)" | tee -a "$STATUS"
