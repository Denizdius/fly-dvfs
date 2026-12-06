#!/bin/bash
# Baseline campaign for the gs comparison: uncapped -> h5 -> static-cap sweep, for selected Qwen3.5 models.
# Runs INSIDE the server's usual image (fly-dvfs:latest) with -v my_volume:/data -v fork:/code.
# usage: campaign_baselines.sh SERVER "MODELS" [REF_OVERRIDE_MHZ]     SERVER = apl21 | apl10
#   PHASES env (default "uncapped h5 static"): order of the phases.
#   STATIC_CAPS env (default "95 90 85 80 75 70 65 60"): static levels after the uncapped (100 %) phase.
# Outputs (same layout as the existing apl21 2B baselines, new <model> sub-directories only):
#   uncapped : /code/static_<server>_v2/sustrel_100/<model>/<shape>   (hook logger observe-only, FRAC = 1)
#   static   : /code/static_<server>_v2/sustrel_<pct>/<model>/<shape> (hook_cap_logger_v2 locks pct % of REF at the first hook step)
#   h5       : /code/h5_logs_<server>/<model>/<shape>                 (snap_h5, sustained clock measured by h5 itself)
#   own log  : /code/baseline_logs_<server>/campaign.log, campaign_status.txt, reference_clock.json
# Workload args = campaign_gs.sh / campaign_static_apl21.sh / campaign_h5.sh on apl21 (apl18-style, gpu-mem-util 0.85,
# --save-gpu-usage). Per (phase, model, dataset): dummy <ds> b64 first (discarded), then b8..b256 o500 (ruler: o128, 16K);
# alpaca/longbench o2000 last. DATASETS env (default "alpaca longbench ruler") selects the datasets.
# 10 s idle between executions; persistence mode on; clocks + default power limit reset before/after every run.
# Existing results are skipped (never overwritten). Pauses before a run while another process uses GPU 0.
# Static caps are pct % of the card's catalog max SM clock: apl21 2430 MHz, apl10 (H100 NVL) 1785 MHz.
set -u
# MIDRUN_EDIT_GUARD: bash reads a script incrementally by byte offset, so editing the file while it runs
# can make it re-execute or fail (apl21/des02 gs v3, commit 2048411). The whole body is one brace group that
# bash must parse completely before running it, and the group ends with exit. Launchers also run a per-run copy.
{
SERVER="$1"; MODELS="${2:-2B}"; SRC=/data/fly-dvfs
case "$SERVER" in
  apl21) MAXMHZ=2430; GI="-i 0" ;;   # apl21: 2 GPUs, only GPU 0 is ours
  apl10) MAXMHZ=1785; GI="-i 0" ;;   # apl10: 1 GPU, H100 NVL
  *) echo "bad server (apl21 | apl10)"; exit 2 ;;
esac
OVERRIDE="${FLYDVFS_REF_OVERRIDE_MHZ:-${3:-$MAXMHZ}}"
PHASES="${PHASES:-uncapped h5 static}"
STATIC_CAPS="${STATIC_CAPS:-95 90 85 80 75 70 65 60}"
SROOT=/code/static_${SERVER}_v2
HROOT=/code/h5_logs_${SERVER}
ROOT=/code/baseline_logs_${SERVER}
mkdir -p "$ROOT" "$SROOT" "$HROOT"; STATUS="$ROOT/campaign_status.txt"
exec > >(tee -a "$ROOT/campaign.log") 2>&1
echo "baselines $SERVER models=[$MODELS] phases=[$PHASES] static_caps=[$STATIC_CAPS] ref=$OVERRIDE start $(date -Is)"

mkdir -p /root/.cache/tokenpowerbench/longbench
[ -s /data/fly-dvfs-grokbot/cache/longbench/data.zip ] && cp /data/fly-dvfs-grokbot/cache/longbench/data.zip /root/.cache/tokenpowerbench/longbench/data.zip && sha256sum /root/.cache/tokenpowerbench/longbench/data.zip
set +u; source "$SRC/TokenPowerBench/.venv/bin/activate"; set -u
export PYTHONUNBUFFERED=1 CUDA_VISIBLE_DEVICES=0 PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True
mkdir -p /data/fly-dvfs-grokbot/work; cd /data/fly-dvfs-grokbot/work
PYTHONPATH=/code/snap_h5 python -c 'import flydvfs_h5, pynvml; print("h5 at", flydvfs_h5.__file__)' || { echo "FATAL: flydvfs_h5 not importable"; exit 2; }
DEFAULT_W=$(nvidia-smi $GI --query-gpu=power.default_limit --format=csv,noheader,nounits | awk '{printf "%d", $1 + 0.5}')
# Deniz 2026-12-04: the H100 NVL on apl10 runs at 400 W. Its vBIOS default (310 W) is not used; nvidia-persistenced is masked
# on apl10, so the limit falls back to 310 W on reboot/driver reload: set it, with persistence, before and after every run.
POWER_W=$DEFAULT_W; [ "$SERVER" = apl10 ] && POWER_W=400
power_ok() {  # apl10 only: enforced power limit == POWER_W and persistence on, else log and return 1 (other servers unchanged)
  [ "$SERVER" = apl10 ] || return 0
  local e pm; e=$(nvidia-smi $GI --query-gpu=enforced.power.limit --format=csv,noheader,nounits | awk '{printf "%d", $1 + 0.5}')
  pm=$(nvidia-smi $GI --query-gpu=persistence_mode --format=csv,noheader)
  [ "$e" = "$POWER_W" ] && [ "$pm" = Enabled ] && return 0
  echo "POWER CHECK FAILED enforced=${e} W want=${POWER_W} W persistence=${pm} $(date -Is)" | tee -a "$STATUS"; return 1
}
reset_gpu() {
  nvidia-smi $GI -pm 1 >/dev/null 2>&1 || echo "pm failed"
  nvidia-smi $GI -rgc >/dev/null 2>&1 || echo "rgc failed"
  nvidia-smi $GI -rmc >/dev/null 2>&1 || echo "rmc failed"
  nvidia-smi $GI -pl "$POWER_W" >/dev/null 2>&1 || echo "pl failed"
  nvidia-smi $GI --query-gpu=persistence_mode,power.limit,clocks.sm,clocks.mem --format=csv,noheader
}
fix_owner() { [ -n "${HOST_UID:-}" ] && chown -R "$HOST_UID" "$ROOT" "$SROOT" "$HROOT" 2>/dev/null; }
trap 'reset_gpu; fix_owner; echo "trap reset $(date -Is)"' EXIT
nvidia-smi $GI --query-gpu=name,driver_version,persistence_mode,power.limit,enforced.power.limit,power.default_limit,clocks.sm,clocks.max.sm --format=csv | tee "$ROOT/gpu_start.csv"

# reference clock for the static caps: busy probe logged, override (catalog max) used, as in campaign_static_apl21.sh
echo "measuring reference sustained clock (uncapped busy probe, always logged) $(date -Is)"
python /code/scripts/grokbot/measure_sustained_probe.py "$ROOT/reference_clock.json" 7
if [ ! -s "$ROOT/reference_clock.json" ]; then echo "FATAL: reference clock probe produced no file"; exit 2; fi
case "$OVERRIDE" in *[!0-9]*|"") echo "FATAL: bad REF_OVERRIDE_MHZ='$OVERRIDE'"; exit 2 ;; esac
SUSTAINED="$OVERRIDE"
python -c "
import json
p = '$ROOT/reference_clock.json'
d = json.load(open(p))
d['probe_sustained_mhz'] = int(d['sustained_mhz'])
d['override_mhz'] = int('$OVERRIDE')
d['used_sustained_mhz'] = int('$OVERRIDE')
d['override_note'] = 'probe logged only; caps use override_mhz (catalog max SM clock)'
json.dump(d, open(p, 'w'), indent=2)
"
echo "probe_sustained_mhz=$(python -c "import json; print(json.load(open('$ROOT/reference_clock.json'))['probe_sustained_mhz'])"); static caps use $SUSTAINED MHz" | tee -a "$STATUS"
reset_gpu > /dev/null

has_result() { [ -d "$1/bench" ] && find "$1/bench" -name 'batch_*_result.json' 2>/dev/null | grep -q .; }

# RULER (prefill-heavy, 3rd dataset, Deniz 2026-12-06): 1024 prompts at 16K from TokenPowerBench/scripts/ruler/gen_ruler.sh,
# shapes ruler_b8..b256 with o128, max-model-len 16512 (= 16384 + 128). DATASETS selects the datasets (default all three);
# ruler is dropped with a status line when its prompt file is missing.
DATASETS="${DATASETS:-alpaca longbench ruler}"
RULER_PROMPTS="${RULER_PROMPTS:-$SRC/TokenPowerBench/ruler/prompts/ruler_16384.json}"; RULER_ML="${RULER_ML:-16512}"
if [[ " $DATASETS " == *" ruler "* ]] && [ ! -s "$RULER_PROMPTS" ]; then
  echo "SKIP dataset ruler: no prompt file $RULER_PROMPTS (run TokenPowerBench/scripts/ruler/gen_ruler.sh)" | tee -a "$STATUS"
  DATASETS=$(echo " $DATASETS " | sed 's/ ruler / /; s/^ *//; s/ *$//')
fi
[ -s "$RULER_PROMPTS" ] && sha256sum "$RULER_PROMPTS"
out_of() { [ "$1" = ruler ] && echo 128 || echo 500; }   # shape output tokens per dataset
has_ds() { [[ " $DATASETS " == *" $1 "* ]]; }
build_cmd() {  # ds b o out -> CMD array (uses $MODEL)
  local ds=$1 b=$2 o=$3 out=$4 ml
  if [ "$ds" = ruler ]; then  # same flags as the apl path; also used on des02 (no per-shape script exists for ruler)
    CMD=(tokenpowerbench --model "$SRC/TokenPowerBench/Qwen3.5-$MODEL" --prompts-file "$RULER_PROMPTS" --num-samples 1024 --batch-sizes "$b" --output-tokens "$o"
      --max-model-len "$RULER_ML" --tensor-parallel-size 1 --gpu-memory-utilization 0.85 --seed 42 --language-model-only
      --monitor gpu_only --save-gpu-usage --output-dir "$out/bench")
    echo "ruler_b${b}_o${o}" > "$out/case.txt"; return 0
  fi
  ml=2048; [ "$ds" = alpaca ] && [ "$o" -gt 500 ] && ml=4096; [ "$ds" = longbench ] && ml=14848
  CMD=(tokenpowerbench --model "$SRC/TokenPowerBench/Qwen3.5-$MODEL" --dataset "$ds" --num-samples 1024 --batch-sizes "$b" --output-tokens "$o"
    --max-model-len "$ml" --tensor-parallel-size 1 --gpu-memory-utilization 0.85 --seed 42 --language-model-only
    --monitor gpu_only --save-gpu-usage --output-dir "$out/bench")
  if [ "$ds" = alpaca ]; then CMD+=(--dataset-path "$SRC/TokenPowerBench/alpaca.jsonl"); else CMD+=(--min-words 800 --max-words 6000); fi
}

run_one() {  # kind(uncapped|static|h5) pct ds b o name
  local kind=$1 pct=$2 ds=$3 b=$4 o=$5 name=$6 rc=0 out frac sock=/tmp/flydvfs_baseline_static.sock lp=""
  case "$kind" in
    h5) out="$HROOT/$MODEL/$name" ;;
    *)  out="$SROOT/sustrel_$pct/$MODEL/$name" ;;
  esac
  if has_result "$out"; then echo "SKIP existing result $kind $pct $MODEL $name $(date -Is)" | tee -a "$STATUS"; return 0; fi
  mkdir -p "$out/bench"
  while [ -n "$(nvidia-smi -i 0 --query-compute-apps=pid --format=csv,noheader)" ]; do
    echo "PAUSE GPU0 busy (other process) before $kind $pct $MODEL $name $(date -Is)" | tee -a "$STATUS"; sleep 60
  done
  build_cmd "$ds" "$b" "$o" "$out"
  printf '%q ' "${CMD[@]}" > "$out/cmd.txt"; echo >> "$out/cmd.txt"
  reset_gpu > "$out/gpu_before.txt"
  power_ok || { echo "ABORT: power limit not ${POWER_W} W before $name" | tee -a "$STATUS"; exit 3; }
  echo "START $kind $pct $MODEL $name $(date -Is)" | tee -a "$STATUS"
  if [ "$kind" = h5 ]; then
    ( export PYTHONPATH=/code/snap_h5${PYTHONPATH:+:$PYTHONPATH}; python -u -m flydvfs_h5 --out "$out" -- "${CMD[@]}" ) > "$out/run.log" 2>&1 || rc=$?
  else
    frac=$(awk "BEGIN{printf \"%.2f\", $pct/100}")
    python /code/scripts/grokbot/hook_cap_logger_v2.py "$sock" "$out" "$frac" "$SUSTAINED" > "$out/logger.log" 2>&1 &
    lp=$!
    sleep 2
    ( export PYTHONPATH=/code/snap_h2/flydvfs/hook FLYDVFS_HOOK_SOCK="$sock"; "${CMD[@]}" ) > "$out/run.log" 2>&1 || rc=$?
    kill -TERM $lp 2>/dev/null; wait $lp 2>/dev/null
  fi
  reset_gpu > "$out/gpu_after.txt"
  echo "END $kind $pct $MODEL $name exit=$rc cap=[$(grep -E 'issued |applied ' "$out/cap.txt" 2>/dev/null | cut -d' ' -f3- | tr '\n' ';')] $(date -Is)" | tee -a "$STATUS"
  fix_owner
  sleep 10   # rest: GPU idle between executions
}

run_set() {  # kind pct : all shapes + one dummy per dataset for $MODEL, h5/static order
  local kind=$1 pct=$2 ds b o
  for ds in $DATASETS; do   # every dataset starts with a discarded dummy (graph capture, dataset load, warm-up)
    o=$(out_of $ds)
    run_one "$kind" "$pct" $ds 64 $o dummy_${ds}_b64
    for b in 8 16 32 64 128 256; do run_one "$kind" "$pct" $ds $b $o ${ds}_b${b}; done
  done
  for ds in alpaca longbench; do has_ds $ds && run_one "$kind" "$pct" $ds 256 2000 ${ds}_b256_o2000; done
}

for PH in $PHASES; do
  echo "=== PHASE $PH start $(date -Is)" | tee -a "$STATUS"
  for MODEL in $MODELS; do
    if [ ! -d "$SRC/TokenPowerBench/Qwen3.5-$MODEL" ]; then echo "SKIP model $MODEL: no $SRC/TokenPowerBench/Qwen3.5-$MODEL" | tee -a "$STATUS"; continue; fi
    case "$PH" in
      uncapped) run_set uncapped 100 ;;
      h5)       run_set h5 - ;;
      static)   for pct in $STATIC_CAPS; do run_set static "$pct"; done ;;
      *) echo "bad phase $PH" | tee -a "$STATUS" ;;
    esac
  done
  echo "=== PHASE $PH end $(date -Is)" | tee -a "$STATUS"
done
echo "baselines $SERVER end $(date -Is)" | tee -a "$STATUS"
fix_owner
exit
}   # end MIDRUN_EDIT_GUARD
