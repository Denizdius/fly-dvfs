#!/bin/bash
# grokbot q4b: Qwen3.5-4B frequency-capping campaign on the RTX 5090 (apl18).
# Copy of Deniz /data/fly-dvfs/scripts/run_campaign_9b.sh (old 5090 campaign) with only these changes:
#  - model Qwen/Qwen3.5-4B; one run (not two); arms baseline + bece6f9 (origin/master HEAD, exported
#    unchanged to /code/asis_bece6f9), no two-way mapping arm, no mapping file swaps in /data/fly-dvfs;
#  - outputs under /data/fly-dvfs-grokbot (never writes /data/fly-dvfs);
#  - flydvfs flags: --delay 40 --cap-window 1 as before; --sample-ms left at the bece6f9 default (250 ms)
#    instead of the old 80 (Deniz: "you do not need to change the ms").
# Order kept: dummy alpaca b128 -> alpaca baseline matrix -> alpaca capping matrix -> dummy longbench b128
# -> longbench baseline -> longbench capping. reset_gpu before/after every case, 15 s cooldown.
# Added: q4b/energy_logger.py (NVML total-energy counter + power, 100 ms) in every arm, to cross-check the harness
# energy (integrated nvmlDeviceGetPowerUsage) against the counter.
set -u
ROOT=/data/fly-dvfs
CODE=/code/asis_bece6f9
STAMP=grokbot_q4b_full
BASE=/data/fly-dvfs-grokbot/trial_results/$STAMP
TR=/data/fly-dvfs-grokbot/flydvfs-results/$STAMP
STATUS="$BASE/campaign_status.txt"
mkdir -p "$BASE" "$TR"
exec > >(tee -a "$BASE/campaign.log") 2>&1
echo "campaign start $(date -Is) code=$CODE (bece6f9) model=Qwen3.5-4B"
set +u; source "$ROOT/TokenPowerBench/.venv/bin/activate"; set -u
export PYTHONUNBUFFERED=1 CUDA_VISIBLE_DEVICES=0 PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True
export PYTHONPATH="$CODE"
mkdir -p /data/fly-dvfs-grokbot/work; cd /data/fly-dvfs-grokbot/work
python -c 'import flydvfs; print("flydvfs from", flydvfs.__file__)'

reset_gpu() {
  nvidia-smi -rgc || true
  nvidia-smi -rmc || true
  nvidia-smi -pm 1 || true
  python -c 'from flydvfs.nvml import Nvml
with Nvml() as nvml:
    nvml.unlock_sm_clock(0)' || true
}

run_case() {
  local phase="$1" run="$2" dataset="$3" batch="$4" out="$5" maxlen="$6"
  local name="${dataset}_b${batch}_o${out}" outdir trace rc=0
  if [[ "$phase" == "dummy" ]]; then outdir="$BASE/dummy/run${run}/${name}"; else outdir="$BASE/run${run}/${phase}/${name}"; fi
  mkdir -p "$outdir"
  echo "START phase=${phase} run=${run} dataset=${dataset} name=${name} batch=${batch} output=${out} max_model_len=${maxlen} $(date -Is)" | tee -a "$STATUS"
  reset_gpu
  rm -f "$outdir/stop_elog"; python -u /code/q4b/energy_logger.py "$outdir/nvml_energy.csv" "$outdir/stop_elog" & local elog=$!
  local -a cmd=(tokenpowerbench --model "$ROOT/TokenPowerBench/Qwen/Qwen3.5-4B" --dataset "$dataset"
    --num-samples 1024 --batch-sizes "$batch" --output-tokens "$out" --max-model-len "$maxlen"
    --tensor-parallel-size 1 --gpu-memory-utilization 0.85 --seed 42 --language-model-only
    --monitor gpu_only --save-gpu-usage --output-dir "$outdir")
  if [[ "$dataset" == "alpaca" ]]; then cmd+=(--dataset-path "$ROOT/TokenPowerBench/alpaca.jsonl"); else cmd+=(--min-words 800 --max-words 6000); fi
  if [[ "$phase" == "baseline" || "$phase" == "dummy" ]]; then
    "${cmd[@]}" || rc=$?
  else
    trace="$TR/run${run}/${phase}/${name}"; mkdir -p "$trace"
    python -u -m flydvfs --gpu 0 --delay 40 --cap-window 1 --output-dir "$trace" -- "${cmd[@]}" || rc=$?
  fi
  touch "$outdir/stop_elog"; wait $elog 2>/dev/null || true
  reset_gpu
  echo "END phase=${phase} run=${run} name=${name} exit=${rc} $(date -Is)" | tee -a "$STATUS"
  sleep 15
}

alpaca_matrix() { local b; for b in 8 16 32 64 128 256; do run_case "$1" "$2" alpaca "$b" 500 2048; done; run_case "$1" "$2" alpaca 256 2000 4096; }
longbench_matrix() { local b; for b in 8 16 32 64 128 256; do run_case "$1" "$2" longbench "$b" 500 14848; done; run_case "$1" "$2" longbench 256 2000 14848; }

one_run() {
  local run="$1"
  echo "===== RUN ${run} $(date -Is) =====" | tee -a "$STATUS"
  run_case dummy "$run" alpaca 128 500 2048
  alpaca_matrix baseline "$run"
  alpaca_matrix bece6f9 "$run"
  run_case dummy "$run" longbench 128 500 14848
  longbench_matrix baseline "$run"
  longbench_matrix bece6f9 "$run"
}
one_run 1
reset_gpu
echo "campaign end $(date -Is)" | tee -a "$STATUS"
chown -R "${HOST_UID:-0}:${HOST_GID:-0}" "$BASE" "$TR" || true
