#!/bin/bash
# grokbot des02 (RTX 4070 Ti) campaign runner. Runs inside the `dvfs` image with
#   -v my_volume:/data -v ~/fly-dvfs-grokbot:/code
# Workloads are the existing /data/fly-dvfs/TokenPowerBench/<case>.sh scripts (same args as the
# des02 baselines), writing only to OUTPUT_DIR under /data/fly-dvfs-grokbot.
# Usage: campaign_des02.sh EXP CONFIGS_FILE CASES_FILE
#   CONFIGS lines: label kind arg [codedir] [extra flydvfs args]
#     kind: static_sm (arg MHz) | static_multi (lgc=210:2577/lmc=5001:5001/pl=250) | flydvfs (arg env a=b,c=d or -)
#   CASES lines: case name, e.g. alpaca_b8_o500
set -u
EXP="$1"; CONFIGS="$2"; CASES="$3"
SRC=/data/fly-dvfs
OUTROOT=/data/fly-dvfs-grokbot/trial_results/grokbot_${EXP}
TRROOT=/data/fly-dvfs-grokbot/flydvfs-results/grokbot_${EXP}
mkdir -p "$OUTROOT" "$TRROOT"
STATUS="$OUTROOT/campaign_status.txt"
exec > >(tee -a "$OUTROOT/campaign.log") 2>&1
echo "campaign $EXP start $(date -Is)"
cp "$CONFIGS" "$OUTROOT/configs.txt"; cp "$CASES" "$OUTROOT/cases.txt"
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
set +u; source "$SRC/TokenPowerBench/.venv/bin/activate"; set -u
export PYTHONUNBUFFERED=1 CUDA_VISIBLE_DEVICES=0 PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True
mkdir -p /data/fly-dvfs-grokbot/work; cd /data/fly-dvfs-grokbot/work
# seed the LongBench zip (a fresh container otherwise re-downloads it and got a truncated file in d1)
mkdir -p /root/.cache/tokenpowerbench/longbench
[ -s /data/fly-dvfs-grokbot/cache/longbench/data.zip ] && cp /data/fly-dvfs-grokbot/cache/longbench/data.zip /root/.cache/tokenpowerbench/longbench/data.zip
DEFAULT_W=$(nvidia-smi --query-gpu=power.default_limit --format=csv,noheader,nounits | awk '{printf "%d", $1 + 0.5}')

reset_gpu() {
  nvidia-smi -rgc >/dev/null || true
  nvidia-smi -rmc >/dev/null || true
  nvidia-smi -pl "$DEFAULT_W" >/dev/null || true
  nvidia-smi -pm 1 >/dev/null || true
  nvidia-smi --query-gpu=power.limit,clocks.sm,clocks.mem --format=csv,noheader
}

run_case() {
  local label="$1" kind="$2" arg="$3" code="${4:-}"; shift 4 || shift $#
  local outdir="$OUTROOT/$label/2B_$NAME" rc=0
  mkdir -p "$outdir"
  echo "START label=$label kind=$kind arg=$arg case=$NAME $(date -Is)" | tee -a "$STATUS"
  reset_gpu
  local -a cmd=(env OUTPUT_DIR="$outdir" bash "$SRC/TokenPowerBench/$NAME.sh")
  case "$kind" in
    baseline) "${cmd[@]}" || rc=$? ;;
    static_sm) nvidia-smi -lgc 210,"$arg" && "${cmd[@]}" || rc=$? ;;
    static_multi)
      local ok=1; IFS=/ read -ra parts <<< "$arg"
      for pp in "${parts[@]}"; do k="${pp%%=*}"; v="${pp#*=}"; v="${v//:/,}"
        nvidia-smi -"$k" "$v" || ok=0; done
      nvidia-smi --query-gpu=power.limit,clocks.max.sm,clocks.mem --format=csv,noheader
      if [[ $ok == 1 ]]; then "${cmd[@]}" || rc=$?; else rc=97; fi ;;
    flydvfs)
      local trace="$TRROOT/$label/2B_$NAME"; mkdir -p "$trace"
      ( if [[ "$arg" != "-" ]]; then IFS=, read -ra kv <<< "$arg"; for a in "${kv[@]}"; do export "$a"; done; fi
        export PYTHONPATH="$code"; cd /data/fly-dvfs-grokbot/work
        python -c 'import flydvfs; print("flydvfs from", flydvfs.__file__)'
        python -u -m flydvfs --gpu 0 --output-dir "$trace" "$@" -- "${cmd[@]}" ) || rc=$? ;;
  esac
  reset_gpu
  echo "END label=$label case=$NAME exit=$rc $(date -Is)" | tee -a "$STATUS"
  sleep 15
}

reset_gpu
nvidia-smi -q -d SUPPORTED_CLOCKS | grep -E "^\s+Memory" || true
NAME=alpaca_b128_o500; run_case dummy baseline - - </dev/null
while read -r -u 3 label kind arg code extra; do
  [[ -z "${label:-}" || "$label" == \#* ]] && continue
  while read -r -u 4 NAME; do
    [[ -z "${NAME:-}" || "$NAME" == \#* ]] && continue
    # shellcheck disable=SC2086
    run_case "$label" "$kind" "$arg" "${code:--}" $extra </dev/null
  done 4< "$CASES"
done 3< "$CONFIGS"
reset_gpu
echo "campaign $EXP end $(date -Is)" | tee -a "$STATUS"
