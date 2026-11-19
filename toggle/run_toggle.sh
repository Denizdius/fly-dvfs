#!/bin/bash
# Toggle test inside the container. No clock or power-limit setting anywhere.
# Usage: bash /code/toggle/run_toggle.sh OUTDIR NUM_SAMPLES [IDLE_TOGGLE_S] [SMOKE]
set -u
OUT="$1"; NS="${2:-2048}"; IDLE_T="${3:-120}"; SMOKE="${4:-0}"
mkdir -p "$OUT"
exec > >(tee -a "$OUT/run.log") 2>&1
T=/code/toggle
DATA=/data/fly-dvfs
MODEL="$DATA/TokenPowerBench/Qwen3.5-2B"
ALPACA="$DATA/TokenPowerBench/alpaca.jsonl"
mark() { python3 -c "import time,sys;print(f'{time.monotonic_ns()},{time.time_ns()},$1')" >> "$OUT/phases.csv"; echo "PHASE $1 $(date -Is)"; }
echo "mono_ns,real_ns,phase" > "$OUT/phases.csv"
echo "toggle test start $(date -Is) host=${HOSTNAME_TAG:-?} samples=$NS idle_toggle=$IDLE_T smoke=$SMOKE"
nvidia-smi -q -d CLOCK,POWER,PERFORMANCE > "$OUT/nvsmi_before.txt" 2>&1
nvidia-smi --query-gpu=name,power.limit,power.default_limit,clocks.sm,clocks.mem,utilization.gpu,memory.used --format=csv > "$OUT/nvsmi_before.csv"
cp "$T/toggler.cc" "$T/nvml_logger.py" "$T/run_toggle.sh" "$OUT/"
g++ -O2 -std=c++17 -I/usr/local/cuda/include "$T/toggler.cc" -o "$OUT/toggler" -L/usr/local/cuda/lib64 -lcuda -lcupti || { echo build failed; exit 1; }
# external tracer: ltrace from apt (container only); record whether it worked
LT=""
if [[ "${USE_LTRACE:-1}" == "1" ]]; then
  if ! command -v ltrace >/dev/null; then
    (export DEBIAN_FRONTEND=noninteractive; timeout 240 apt-get update -qq >/dev/null 2>&1 && timeout 240 apt-get install -y -qq ltrace >/dev/null 2>&1) || echo "ltrace install failed"
  fi
  command -v ltrace >/dev/null && LT="ltrace -f -tt -T -e cupti* -o $OUT/ltrace.txt"
  echo "ltrace: ${LT:-not available}"
fi
export CUDA_VISIBLE_DEVICES=0
unset CUDA_INJECTION64_PATH FLYDVFS_SAMPLE_PATH FLYDVFS_CUPTI_ONLY
rm -f "$OUT/stop_toggle" "$OUT/stop_nvml"
python3 "$T/nvml_logger.py" "$OUT/nvml.csv" "$OUT/stop_nvml" &
NV=$!
mark control_noproc_start
sleep 20
mark toggler_launch
TOGGLE_EVENTS="$OUT/events.csv" TOGGLE_SAMPLES="$OUT/samples.jsonl" TOGGLE_STOP_FILE="$OUT/stop_toggle" \
TOGGLE_ON_S=5 TOGGLE_OFF_S=5 TOGGLE_CTX_S=20 FLYDVFS_INTERVAL_NS=250000000 \
  $LT "$OUT/toggler" > "$OUT/toggler.log" 2>&1 &
TG=$!
sleep $((20 + IDLE_T))
if [[ "$SMOKE" != "1" ]]; then
  mark bench_start
  set +u; source "$DATA/TokenPowerBench/.venv/bin/activate"; set -u
  export PYTHONUNBUFFERED=1 PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True
  [[ "${HOSTNAME_TAG:-}" == des02 ]] && export TORCH_DIST_USE_NCCL2=0
  python -u "$T/run_bench.py" --model "$MODEL" --dataset alpaca --num-samples "$NS" --batch-sizes 64 --output-tokens 500 \
    --tensor-parallel-size 1 --gpu-memory-utilization "${GPU_MEM_UTIL:-0.85}" --seed 42 --language-model-only --monitor gpu_only \
    --save-gpu-usage --output-dir "$OUT/bench" --dataset-path "$ALPACA" --max-model-len 2048 > "$OUT/bench.log" 2>&1
  echo "bench exit $?"
  deactivate 2>/dev/null || true
  mark bench_end
  sleep 40
fi
mark toggler_stop_request
touch "$OUT/stop_toggle"; wait $TG; echo "toggler exit $?"
mark control_tail_start
sleep 20
mark end
touch "$OUT/stop_nvml"; wait $NV
nvidia-smi -q -d CLOCK,POWER,PERFORMANCE > "$OUT/nvsmi_after.txt" 2>&1
nvidia-smi --query-gpu=name,power.limit,power.default_limit,clocks.sm,clocks.mem,utilization.gpu,memory.used --format=csv > "$OUT/nvsmi_after.csv"
chown -R "${HOST_UID:-0}:${HOST_GID:-0}" "$OUT" || true
echo "toggle test end $(date -Is)"
