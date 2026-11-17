#!/bin/bash
# grokbot campaign runner v2 (fork only; adds static_multi). Runs inside the dfvs image with
#   -v my_volume:/data -v ~/fly-dvfs-grokbot:/code
# Usage: campaign.sh EXP CONFIGS_FILE CASES_FILE
#   CONFIGS_FILE lines: label kind arg [codedir] [extra flydvfs args...]
#     kind = static_sm (arg = SM upper cap MHz, lgc 180,arg)
#            static_pl (arg = power limit W)
#            flydvfs   (arg = env assignments a=b,c=d or -, codedir = code root)
#   CASES_FILE lines: model dataset batch out maxlen     (model = 2B | 9B)
# Never touches /data/fly-dvfs except reading its venv, models and datasets.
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
set +u; source "$SRC/TokenPowerBench/.venv/bin/activate"; set -u
export PYTHONUNBUFFERED=1 CUDA_VISIBLE_DEVICES=0 PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True
mkdir -p /data/fly-dvfs-grokbot/work; cd /data/fly-dvfs-grokbot/work

reset_gpu() {
  nvidia-smi -rgc >/dev/null || true
  nvidia-smi -rmc >/dev/null || true
  nvidia-smi -pl 600 >/dev/null || true
  nvidia-smi -pm 1 >/dev/null || true
  nvidia-smi --query-gpu=power.limit,clocks.sm,clocks.mem --format=csv,noheader
}

run_case() {  # label kind arg codedir extra... ; then case fields via globals
  local label="$1" kind="$2" arg="$3" code="${4:-}"; shift 4 || shift $#
  local name="${MODEL}_${DS}_b${B}_o${O}"
  local outdir="$OUTROOT/$label/$name" rc=0
  mkdir -p "$outdir"
  echo "START label=$label kind=$kind arg=$arg case=$name $(date -Is)" | tee -a "$STATUS"
  reset_gpu
  local -a cmd=(tokenpowerbench --model "$SRC/TokenPowerBench/Qwen3.5-$MODEL" --dataset "$DS"
    --num-samples 1024 --batch-sizes "$B" --output-tokens "$O" --max-model-len "$ML"
    --tensor-parallel-size 1 --gpu-memory-utilization 0.85 --seed 42 --language-model-only
    --monitor gpu_only --save-gpu-usage --output-dir "$outdir")
  if [[ "$DS" == alpaca ]]; then cmd+=(--dataset-path "$SRC/TokenPowerBench/alpaca.jsonl"); else cmd+=(--min-words 800 --max-words 6000); fi
  case "$kind" in
    baseline) "${cmd[@]}" || rc=$? ;;
    static_sm) nvidia-smi -lgc 180,"$arg" && "${cmd[@]}" || rc=$? ;;
    static_pl) nvidia-smi -pl "$arg" && "${cmd[@]}" || rc=$? ;;
    static_multi)  # arg like lgc=180:2598/lmc=405:7001/pl=450
      local ok=1; IFS=/ read -ra parts <<< "$arg"
      for pp in "${parts[@]}"; do k="${pp%%=*}"; v="${pp#*=}"; v="${v//:/,}"
        nvidia-smi -"$k" "$v" || ok=0; done
      nvidia-smi --query-gpu=power.limit,clocks.max.sm,clocks.mem --format=csv,noheader
      if [[ $ok == 1 ]]; then "${cmd[@]}" || rc=$?; else rc=97; fi ;;
    flydvfs)
      local trace="$TRROOT/$label/$name"; mkdir -p "$trace"
      ( if [[ "$arg" != "-" ]]; then IFS=, read -ra kv <<< "$arg"; for a in "${kv[@]}"; do export "$a"; done; fi
        export PYTHONPATH="$code"; cd /data/fly-dvfs-grokbot/work
        python -c 'import flydvfs,sys; print("flydvfs from", flydvfs.__file__)'
        python -u -m flydvfs --gpu 0 --output-dir "$trace" "$@" -- "${cmd[@]}" ) || rc=$? ;;
  esac
  reset_gpu
  echo "END label=$label case=$name exit=$rc $(date -Is)" | tee -a "$STATUS"
  sleep 15
}

reset_gpu
# warm-up (not used in results), matches the old campaigns' dummy case
MODEL=$(awk 'NF&&$1!~/^#/{print $1; exit}' "$CASES"); DS=alpaca; B=128; O=500; ML=2048
run_case dummy baseline - - </dev/null
while read -r -u 3 label kind arg code extra; do
  [[ -z "${label:-}" || "$label" == \#* ]] && continue
  while read -r -u 4 MODEL DS B O ML; do
    [[ -z "${MODEL:-}" || "$MODEL" == \#* ]] && continue
    # shellcheck disable=SC2086
    run_case "$label" "$kind" "$arg" "${code:--}" $extra </dev/null
  done 4< "$CASES"
done 3< "$CONFIGS"
reset_gpu
echo "campaign $EXP end $(date -Is)" | tee -a "$STATUS"
