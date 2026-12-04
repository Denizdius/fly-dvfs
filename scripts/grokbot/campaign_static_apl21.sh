#!/bin/bash
# static-cap v2 for apl21 (RTX PRO 6000 Blackwell, GPU 0), copy of campaign_static_v2.sh.
# Differences: SERVER apl21 uses the apl18 tokenpowerbench args; CAPS include 100 (= uncapped baseline,
# logger observe-only since FRAC>=1); before each run waits while any compute process is on GPU 0.
# (orig header) static-cap v2 (Qwen3.5-2B, one rep). Runs INSIDE the server's usual image
# with -v my_volume:/data -v fork:/code.
# usage: campaign_static_v2.sh SERVER [REF_OVERRIDE_MHZ]
#   SERVER = apl18 | des02 | apl11
#   Optional REF_OVERRIDE_MHZ (or env FLYDVFS_REF_OVERRIDE_MHZ) is used as the
#   cap reference. The campaign-start busy probe still runs and is logged only.
#   For static campaigns, pass nvmlDeviceGetMaxClockInfo(SM) (catalog max).
#   Dynamic capping (h5) uses the sustained clock; static caps use max.
#
# Hook-gated sustrel v2: unlocked through load/warm-up; at the FIRST scheduler
# step from the hook, lock FRAC x a reference SM clock measured once at campaign
# start (short uncapped busy probe), never a clock measured during generation
# and never a fixed delay. 10 s idle between executions. reset_gpu enables
# persistence mode on every server; clocks + default power limit are reset on
# apl11/apl18, with clock-reset errors tolerated on des02. Dummy alpaca b64
# then dummy longbench b64 are run first for each cap/dataset (warm-up;
# discarded). Results go to /code/static_${SERVER}_v2/sustrel_<pct>/2B/.
set -u
# MIDRUN_EDIT_GUARD: bash reads a script incrementally by byte offset, so editing the file while it runs
# can make it re-execute or fail (apl21/des02 gs v3, commit 2048411). The whole body is one brace group that
# bash must parse completely before running it, and the group ends with exit. Launchers also run a per-run copy.
{
SERVER="$1"; SRC=/data/fly-dvfs
OVERRIDE="${FLYDVFS_REF_OVERRIDE_MHZ:-${2:-}}"
case "$SERVER" in
  apl18|des02|apl11|apl21) ;;
  *) echo "bad server"; exit 2 ;;
esac
ROOT=/code/static_${SERVER}_v2
CAPS="${CAPS_OVERRIDE:-100 90 80 70 60}"
STATUS=$ROOT/campaign_v2_status.txt
mkdir -p "$ROOT"
exec > >(tee -a "$ROOT/campaign_v2.log") 2>&1
echo "static v2 $SERVER caps=$CAPS start $(date -Is)"

if [ "$SERVER" = des02 ]; then
python3 - << "ENDPY"
from pathlib import Path
path = Path("/usr/local/lib/python3.12/dist-packages/transformers/dependency_versions_table.py")
text = path.read_text(); old = "\"huggingface-hub\": \"huggingface-hub>=1.5.0,<2.0\","
if old in text:
    path.write_text(text.replace(old, "\"huggingface-hub\": \"huggingface-hub>=1.5.0\",", 1))
    for name in ("dependency_versions_table.cpython-312.pyc", "dependency_versions_check.cpython-312.pyc"):
        f = path.parent / "__pycache__" / name
        if f.exists(): f.unlink()
    print("Removed the huggingface-hub upper bound in this container")
ENDPY
fi

mkdir -p /root/.cache/tokenpowerbench/longbench
[ -s /data/fly-dvfs-grokbot/cache/longbench/data.zip ] && cp /data/fly-dvfs-grokbot/cache/longbench/data.zip /root/.cache/tokenpowerbench/longbench/data.zip && sha256sum /root/.cache/tokenpowerbench/longbench/data.zip
set +u; source "$SRC/TokenPowerBench/.venv/bin/activate"; set -u
export PYTHONUNBUFFERED=1 CUDA_VISIBLE_DEVICES=0 PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True
mkdir -p /data/fly-dvfs-grokbot/work; cd /data/fly-dvfs-grokbot/work
DEFAULT_W=$(nvidia-smi --query-gpu=power.default_limit --format=csv,noheader,nounits | awk '{printf "%d", $1 + 0.5}')

reset_gpu() {
  echo "=== reset_gpu $(date -Is) ==="
  nvidia-smi -pm 1
  echo "pm_exit=$?"
  if [ "$SERVER" = des02 ]; then
    nvidia-smi -rgc || echo "rgc skipped/failed exit=$?"
    nvidia-smi -rmc || echo "rmc skipped/failed exit=$?"
    nvidia-smi -pl "$DEFAULT_W" || echo "pl skipped/failed exit=$?"
  else
    nvidia-smi -rgc; echo "rgc_exit=$?"
    nvidia-smi -rmc; echo "rmc_exit=$?"
    nvidia-smi -pl "$DEFAULT_W"; echo "pl_exit=$?"
  fi
  nvidia-smi --query-gpu=persistence.mode,power.limit,clocks.sm,clocks.mem --format=csv
}

fix_owner() { [ -n "${HOST_UID:-}" ] && chown -R "$HOST_UID" "$ROOT" 2>/dev/null; }
trap 'reset_gpu; fix_owner; echo "trap reset $(date -Is)"' EXIT
reset_gpu | tee "$ROOT/gpu_start_v2.txt"

echo "measuring reference sustained clock (uncapped busy probe, always logged) $(date -Is)"
python /code/scripts/grokbot/measure_sustained_probe.py "$ROOT/reference_clock.json" 7
if [ ! -s "$ROOT/reference_clock.json" ]; then
  echo "FATAL: reference clock probe produced no file"; exit 2
fi
PROBE=$(python -c "import json; print(int(json.load(open('$ROOT/reference_clock.json'))['sustained_mhz']))")
if [ -z "$PROBE" ] || [ "$PROBE" -le 0 ]; then
  echo "FATAL: bad probe sustained_mhz='$PROBE'"; exit 2
fi
if [ -n "${OVERRIDE:-}" ]; then
  case "$OVERRIDE" in
    *[!0-9]*) echo "FATAL: bad REF_OVERRIDE_MHZ='$OVERRIDE'"; exit 2 ;;
  esac
  if [ "$OVERRIDE" -le 0 ]; then
    echo "FATAL: bad REF_OVERRIDE_MHZ='$OVERRIDE'"; exit 2
  fi
  SUSTAINED="$OVERRIDE"
  python -c "
import json
p = '$ROOT/reference_clock.json'
d = json.load(open(p))
d['probe_sustained_mhz'] = int(d['sustained_mhz'])
d['override_mhz'] = int('$OVERRIDE')
d['used_sustained_mhz'] = int('$OVERRIDE')
d['override_note'] = 'probe logged only; caps use override_mhz'
json.dump(d, open(p, 'w'), indent=2)
open(p, 'a').write('\n')
"
  echo "probe logged only: probe_sustained_mhz=$PROBE; using override sustained_mhz=$SUSTAINED" | tee -a "$STATUS"
else
  SUSTAINED="$PROBE"
  python -c "
import json
p = '$ROOT/reference_clock.json'
d = json.load(open(p))
d['probe_sustained_mhz'] = int(d['sustained_mhz'])
d['used_sustained_mhz'] = int(d['sustained_mhz'])
json.dump(d, open(p, 'w'), indent=2)
open(p, 'a').write('\n')
"
  echo "reference sustained_mhz=$SUSTAINED (from probe)" | tee -a "$STATUS"
fi
export FLYDVFS_SUSTAINED_MHZ="$SUSTAINED"
echo "reference used_sustained_mhz=$SUSTAINED $(python -c "import json; print(json.load(open('$ROOT/reference_clock.json')))")" | tee -a "$STATUS"
reset_gpu | tee -a "$ROOT/gpu_start_v2.txt"

has_result() {
  local out="$1"
  [ -d "$out/bench" ] && find "$out/bench" -name 'batch_*_result.json' 2>/dev/null | grep -q .
}

build_cmd() {  # ds b o out -> CMD array
  local ds=$1 b=$2 o=$3 out=$4 ml
  CMD=()
  if [ "$SERVER" = des02 ]; then
    CMD=(env OUTPUT_DIR="$out/bench" bash -c 'exec bash <(sed "s|^export PYTHONPATH=|export PYTHONPATH=\${PYTHONPATH:+\$PYTHONPATH:}|" "$0")' "$SRC/TokenPowerBench/${ds}_b${b}_o${o}.sh")
    echo "${ds}_b${b}_o${o}" > "$out/case.txt"
  elif [ "$SERVER" = apl18 ] || [ "$SERVER" = apl21 ]; then
    ml=2048; [ "$ds" = alpaca ] && [ "$o" -gt 500 ] && ml=4096; [ "$ds" = longbench ] && ml=14848
    CMD=(tokenpowerbench --model "$SRC/TokenPowerBench/Qwen3.5-2B" --dataset "$ds" --num-samples 1024 --batch-sizes "$b" --output-tokens "$o"
      --max-model-len "$ml" --tensor-parallel-size 1 --gpu-memory-utilization 0.85 --seed 42 --language-model-only
      --monitor gpu_only --save-gpu-usage --output-dir "$out/bench")
    if [ "$ds" = alpaca ]; then CMD+=(--dataset-path "$SRC/TokenPowerBench/alpaca.jsonl"); else CMD+=(--min-words 800 --max-words 6000); fi
  else
    ml=2048; [ "$ds" = alpaca ] && [ "$o" -gt 500 ] && ml=4096; [ "$ds" = longbench ] && ml=14848
    CMD=(tokenpowerbench --model "$SRC/TokenPowerBench/Qwen3.5-2B" --dataset "$ds" --num-samples 1024 --batch-sizes "$b" --output-tokens "$o"
      --max-model-len "$ml" --tensor-parallel-size 1 --gpu-memory-utilization 0.9 --seed 42 --language-model-only
      --monitor gpu_only --output-dir "$out/bench")
    if [ "$ds" = longbench ]; then CMD+=(--min-words 800 --max-words 6000); fi
  fi
}

run_one() {  # pct frac ds b o name
  local pct=$1 frac=$2 ds=$3 b=$4 o=$5 name=$6 rc=0
  local out="$ROOT/sustrel_$pct/2B/$name" sock=/tmp/grokbot_static_v2.sock
  mkdir -p "$out/bench"
  if has_result "$out"; then
    echo "SKIP existing result sustrel_$pct $name $(date -Is)" | tee -a "$STATUS"
    return 0
  fi
  while [ -n "$(nvidia-smi -i 0 --query-compute-apps=pid --format=csv,noheader)" ]; do
    echo "PAUSE GPU0 busy (other process) before sustrel_$pct $name $(date -Is)" | tee -a "$STATUS"; sleep 60
  done
  build_cmd "$ds" "$b" "$o" "$out"
  printf '%q ' "${CMD[@]}" > "$out/cmd.txt"; echo >> "$out/cmd.txt"
  reset_gpu > "$out/gpu_before.txt"
  echo "START sustrel_$pct $name $(date -Is)" | tee -a "$STATUS"
  python /code/scripts/grokbot/hook_cap_logger_v2.py "$sock" "$out" "$frac" "$SUSTAINED" > "$out/logger.log" 2>&1 &
  local lp=$!
  sleep 2
  ( export PYTHONPATH=/code/snap_h2/flydvfs/hook FLYDVFS_HOOK_SOCK="$sock"; "${CMD[@]}" ) > "$out/run.log" 2>&1 || rc=$?
  kill -TERM $lp 2>/dev/null; wait $lp 2>/dev/null
  reset_gpu > "$out/gpu_after.txt"
  echo "END sustrel_$pct $name exit=$rc $(grep rows= "$out/logger_info.txt" 2>/dev/null) cap=[$(grep -E 'issued |applied ' "$out/cap.txt" 2>/dev/null | cut -d' ' -f3-)] $(date -Is)" | tee -a "$STATUS"
  fix_owner
  sleep 10
}

run_arm() {  # pct frac
  local pct=$1 frac=$2 ds b
  mkdir -p "$ROOT/sustrel_$pct/2B"
  for ds in alpaca longbench; do
    if [ "$ds" = alpaca ]; then run_one "$pct" "$frac" alpaca 64 500 dummy_alpaca_b64
    else run_one "$pct" "$frac" longbench 64 500 dummy_longbench_b64; fi
    for b in 8 16 32 64 128 256; do
      run_one "$pct" "$frac" "$ds" "$b" 500 "${ds}_b${b}"
    done
  done
  run_one "$pct" "$frac" alpaca 256 2000 alpaca_b256_o2000
  run_one "$pct" "$frac" longbench 256 2000 longbench_b256_o2000
}

for pct in $CAPS; do
  frac=$(awk "BEGIN{printf \"%.2f\", $pct/100}")
  run_arm "$pct" "$frac"
done
echo "static v2 $SERVER end $(date -Is)" | tee -a "$STATUS"
fix_owner
exit
}   # end MIDRUN_EDIT_GUARD
