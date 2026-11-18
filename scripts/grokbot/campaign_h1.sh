#!/bin/bash
# grokbot h1 runner = campaign_x.sh, but on des02 the workload .sh keeps the inherited PYTHONPATH (flydvfs hook dir) instead of overwriting it; original .sh untouched.
# grokbot overhead experiment runner (fork only), interleaved: for rep, for case, for arm.
# Works on apl18 (image dfvs:latest, tokenpowerbench args = compare_20261111) and on des02
# (image dvfs, workloads = /data/fly-dvfs/TokenPowerBench/<case>.sh, args = des02 baselines).
# Usage: campaign_x.sh EXP ARMS_FILE CASES_FILE REPS
#   ARMS lines: label kind arg [codedir] [extra flydvfs args]; kind = baseline | flydvfs
#   CASES lines: apl18 "2B alpaca 8 500 2048"; des02 "alpaca_b8_o500"
# Every case also logs nvidia-smi (sm clock, mem clock, power, util) every 500 ms to smi.csv
# (same for every arm, so it does not bias the comparison).
set -u
EXP="$1"; ARMS="$2"; CASES="$3"; REPS="${4:-2}"
SRC=/data/fly-dvfs
OUTROOT=/data/fly-dvfs-grokbot/trial_results/grokbot_${EXP}
TRROOT=/data/fly-dvfs-grokbot/flydvfs-results/grokbot_${EXP}
mkdir -p "$OUTROOT" "$TRROOT"
STATUS="$OUTROOT/campaign_status.txt"
exec > >(tee -a "$OUTROOT/campaign.log") 2>&1
DES02=0; [ -d "$SRC/trial_results/baseline/run1" ] && DES02=1
# apl11 (A100): match the original qwen35_2b_rN runs (gpu util 0.9, built-in alpaca, no --save-gpu-usage) so their baselines apply
A100=0; nvidia-smi --query-gpu=name --format=csv,noheader | grep -q A100 && A100=1
echo "campaign $EXP start $(date -Is) des02=$DES02 a100=$A100 reps=$REPS"
cp "$ARMS" "$OUTROOT/arms.txt"; cp "$CASES" "$OUTROOT/cases.txt"
if [ $DES02 = 1 ]; then
python3 - << "PY"
from pathlib import Path
path = Path("/usr/local/lib/python3.12/dist-packages/transformers/dependency_versions_table.py")
text = path.read_text()
old = "\"huggingface-hub\": \"huggingface-hub>=1.5.0,<2.0\","
if old in text:
    path.write_text(text.replace(old, "\"huggingface-hub\": \"huggingface-hub>=1.5.0\",", 1))
    for name in ("dependency_versions_table.cpython-312.pyc", "dependency_versions_check.cpython-312.pyc"):
        f = path.parent / "__pycache__" / name
        if f.exists(): f.unlink()
    print("Removed the huggingface-hub upper bound in this container")
PY
mkdir -p /root/.cache/tokenpowerbench/longbench
[ -s /data/fly-dvfs-grokbot/cache/longbench/data.zip ] && cp /data/fly-dvfs-grokbot/cache/longbench/data.zip /root/.cache/tokenpowerbench/longbench/data.zip
fi
# grokbot 2026-11-18: seed the verified LongBench zip on every server (apl18 h1f lost all longbench runs to a failed HF download)
mkdir -p /root/.cache/tokenpowerbench/longbench
if [ -s /data/fly-dvfs-grokbot/cache/longbench/data.zip ]; then cp /data/fly-dvfs-grokbot/cache/longbench/data.zip /root/.cache/tokenpowerbench/longbench/data.zip; sha256sum /root/.cache/tokenpowerbench/longbench/data.zip; fi
set +u; source "$SRC/TokenPowerBench/.venv/bin/activate"; set -u
export PYTHONUNBUFFERED=1 CUDA_VISIBLE_DEVICES=0 PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True
mkdir -p /data/fly-dvfs-grokbot/work; cd /data/fly-dvfs-grokbot/work
DEFAULT_W=$(nvidia-smi --query-gpu=power.default_limit --format=csv,noheader,nounits | awk '{printf "%d", $1 + 0.5}')

reset_gpu() {
  nvidia-smi -rgc >/dev/null || true
  nvidia-smi -rmc >/dev/null || true
  nvidia-smi -pl "$DEFAULT_W" >/dev/null || true
  nvidia-smi -pm 1 >/dev/null || true
  nvidia-smi --query-gpu=power.limit,clocks.sm,clocks.mem --format=csv,noheader
}

build_cmd() {  # sets CMD and NAME from the case line
  if [ $DES02 = 1 ]; then
    NAME="2B_$1"; CMD=(env OUTPUT_DIR="$OUTDIR" bash -c 'exec bash <(sed "s|^export PYTHONPATH=|export PYTHONPATH=\${PYTHONPATH:+\$PYTHONPATH:}|" "$0")' "$SRC/TokenPowerBench/$1.sh")
  else
    local m=$1 ds=$2 b=$3 o=$4 ml=$5
    NAME="${m}_${ds}_b${b}_o${o}"
    CMD=(tokenpowerbench --model "$SRC/TokenPowerBench/Qwen3.5-$m" --dataset "$ds"
      --num-samples 1024 --batch-sizes "$b" --output-tokens "$o" --max-model-len "$ml"
      --tensor-parallel-size 1 --gpu-memory-utilization 0.85 --seed 42 --language-model-only
      --monitor gpu_only --save-gpu-usage --output-dir "$OUTDIR")
    if [ $A100 = 1 ]; then
      CMD=(tokenpowerbench --model "$SRC/TokenPowerBench/Qwen3.5-$m" --dataset "$ds"
        --num-samples 1024 --batch-sizes "$b" --output-tokens "$o" --max-model-len "$ml"
        --tensor-parallel-size 1 --gpu-memory-utilization 0.9 --seed 42 --language-model-only
        --monitor gpu_only --output-dir "$OUTDIR")
      if [[ "$ds" == longbench ]]; then CMD+=(--min-words 800 --max-words 6000); fi
    elif [[ "$ds" == alpaca ]]; then CMD+=(--dataset-path "$SRC/TokenPowerBench/alpaca.jsonl"); else CMD+=(--min-words 800 --max-words 6000); fi
  fi
}

run_case() {  # rep label kind arg codedir extra... ; case fields in CASE_FIELDS
  local rep="$1" label="$2" kind="$3" arg="$4" code="${5:-}"; shift 5 || shift $#
  local rc=0
  OUTDIR=/tmp/x; build_cmd "${CASE_FIELDS[@]}"
  OUTDIR="$OUTROOT/$label/$NAME"; mkdir -p "$OUTDIR"; build_cmd "${CASE_FIELDS[@]}"
  echo "START rep=$rep label=$label kind=$kind case=$NAME $(date -Is)" | tee -a "$STATUS"
  reset_gpu
  local smi="$OUTDIR/smi_r${rep}.csv"
  nvidia-smi --query-gpu=timestamp,clocks.sm,clocks.mem,power.draw,utilization.gpu,pstate --format=csv,noheader,nounits -lms 500 > "$smi" 2>/dev/null &
  local smipid=$!
  case "$kind" in
    baseline) "${CMD[@]}" || rc=$? ;;
    flydvfs)
      local trace="$TRROOT/$label/$NAME/r$rep"; mkdir -p "$trace"
      ( if [[ "$arg" != "-" ]]; then IFS=, read -ra kv <<< "$arg"; for a in "${kv[@]}"; do export "$a"; done; fi
        export PYTHONPATH="$code"; cd /data/fly-dvfs-grokbot/work
        python -c 'import flydvfs; print("flydvfs from", flydvfs.__file__)'
        python -u -m flydvfs --gpu 0 --output-dir "$trace" "$@" -- "${CMD[@]}" ) || rc=$? ;;
  esac
  kill $smipid 2>/dev/null; wait $smipid 2>/dev/null
  reset_gpu
  echo "END rep=$rep label=$label case=$NAME exit=$rc $(date -Is)" | tee -a "$STATUS"
  sleep 15
}

reset_gpu
# warm-up, not used
if [ $DES02 = 1 ]; then CASE_FIELDS=(alpaca_b128_o500); else CASE_FIELDS=(2B alpaca 128 500 2048); fi
run_case 0 dummy baseline - - </dev/null
for rep in $(seq 1 "$REPS"); do
  while read -r -u 4 -a CASE_FIELDS; do
    [[ ${#CASE_FIELDS[@]} -eq 0 || "${CASE_FIELDS[0]}" == \#* ]] && continue
    while read -r -u 3 label kind arg code extra; do
      [[ -z "${label:-}" || "$label" == \#* ]] && continue
      # shellcheck disable=SC2086
      run_case "$rep" "$label" "$kind" "$arg" "${code:--}" $extra </dev/null
    done 3< "$ARMS"
  done 4< "$CASES"
done
reset_gpu
echo "campaign $EXP end $(date -Is)" | tee -a "$STATUS"
