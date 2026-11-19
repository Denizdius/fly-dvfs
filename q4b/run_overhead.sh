#!/bin/bash
# CUPTI overhead on committed fly-dvfs bece6f9, plus the cupti-idle callback flag.
# Qwen3.5-4B (grokbot q4b copy of Deniz run_cupti_overhead.sh: model, RES, plain only, arms baseline + rate-250 = default interval).
set -u
DATA=/data/fly-dvfs
CODE=/exp/src
RES=/exp/runs/overhead_$(date +%Y%m%d_%H%M%S)
MODEL="$DATA/TokenPowerBench/Qwen/Qwen3.5-4B"
ALPACA="$DATA/TokenPowerBench/alpaca.jsonl"
STATUS="$RES/campaign_status.txt"
mkdir -p "$RES"
exec > >(tee -a "$RES/campaign.log") 2>&1

echo "campaign start $(date -Is) code bece6f9+cupti-only (copy of ~/flydvfs_5090_investigation/cupti_overhead/src) model Qwen3.5-4B arms baseline vs rate-250 (default)"

set +u
source "$DATA/TokenPowerBench/.venv/bin/activate"
set -u
export PYTHONUNBUFFERED=1
export CUDA_VISIBLE_DEVICES=0
export PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True

echo "building sampler $(date -Is)"
g++ -shared -fPIC -O2 -std=c++17 -I/usr/local/cuda/include \
  "$CODE/flydvfs/native/sampler.cc" -o "$CODE/flydvfs/native/libflydvfs_sampler.so" \
  -L/usr/local/cuda/lib64 -lcuda -lcupti -ldl -pthread
SO="$CODE/flydvfs/native/libflydvfs_sampler.so"

# The GPU is reset on the host before this container starts. A reset from
# inside the container is refused, because this process is the client holding
# the device. Here we only unlock clocks and wait until the device answers.
reboot_gpu() {
  echo "waiting for GPU after host reset $(date -Is)"
  local i
  for i in $(seq 1 60); do
    if nvidia-smi >/dev/null 2>&1; then
      echo "GPU back $(date -Is)"
      nvidia-smi -rgc >/dev/null 2>&1 || true
      nvidia-smi -pm 1 >/dev/null 2>&1 || true
      return 0
    fi
    sleep 2
  done
  echo "GPU did not come back" >&2
  return 1
}

reset_clocks() {
  nvidia-smi -rgc >/dev/null 2>&1 || true
  nvidia-smi -pm 1 >/dev/null 2>&1 || true
}

run_case() {
  local phase="$1" dataset="$2" batch="$3" mode="$4" samples="$5" out_tokens="$6"
  local name="${dataset}_b${batch}_${mode}"
  local outdir="$RES/$phase/$name"
  local rc=0
  local reader=""
  mkdir -p "$outdir"
  echo "START phase=${phase} dataset=${dataset} batch=${batch} mode=${mode} $(date -Is)" | tee -a "$STATUS"
  reset_clocks
  local -a cmd=(
    python -u /exp/run_bench.py
    --model "$MODEL"
    --dataset "$dataset"
    --num-samples "$samples"
    --batch-sizes "$batch"
    --output-tokens "$out_tokens"
    --tensor-parallel-size 1
    --gpu-memory-utilization 0.85
    --seed 42
    --language-model-only
    --monitor gpu_only
    --save-gpu-usage
    --output-dir "$outdir"
  )
  if [[ "$dataset" == "alpaca" ]]; then
    cmd+=(--dataset-path "$ALPACA" --max-model-len 2048)
  else
    cmd+=(--min-words 800 --max-words 6000 --max-model-len 14848)
  fi
  unset FLYDVFS_SAMPLE_PATH FLYDVFS_CUPTI_ONLY FLYDVFS_INTERVAL_NS FLYDVFS_TORCH_PROFILER_DIR CUDA_INJECTION64_PATH
  if [[ "$phase" == "profiler" ]]; then
    export FLYDVFS_TORCH_PROFILER_DIR="$outdir/profiler"
  fi
  case "$mode" in
    baseline) ;;
    cupti-idle)
      export CUDA_INJECTION64_PATH="$SO"
      export FLYDVFS_CUPTI_ONLY=1
      ;;
    rate-*)
      local ms="${mode#rate-}"
      export CUDA_INJECTION64_PATH="$SO"
      export FLYDVFS_INTERVAL_NS=$((ms * 1000000))
      rm -f "$outdir/samples.fifo"
      mkfifo "$outdir/samples.fifo"
      cat "$outdir/samples.fifo" > "$outdir/samples.jsonl" &
      reader=$!
      export FLYDVFS_SAMPLE_PATH="$outdir/samples.fifo"
      ;;
    *) echo "unknown mode $mode" >&2; return 1 ;;
  esac
  "${cmd[@]}" || rc=$?
  if [[ -n "$reader" ]]; then
    kill "$reader" 2>/dev/null || true
    wait "$reader" 2>/dev/null || true
  fi
  reset_clocks
  echo "END phase=${phase} dataset=${dataset} batch=${batch} mode=${mode} exit=${rc} $(date -Is)" | tee -a "$STATUS"
  sleep 10
}

reboot_gpu || exit 1
run_case dummy alpaca 64 baseline 32 16
run_case dummy longbench 64 baseline 32 16

for phase in plain; do
  for dataset in alpaca longbench; do
    for batch in 64 128 256; do
      for mode in baseline rate-250; do
        run_case "$phase" "$dataset" "$batch" "$mode" 1024 500
      done
    done
  done
done

echo "campaign end $(date -Is)" | tee -a "$STATUS"
chown -R "${HOST_UID:-0}:${HOST_GID:-0}" "$RES" "$CODE/flydvfs/native/libflydvfs_sampler.so" || true
