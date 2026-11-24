#!/bin/bash
# grokbot static-cap fill (Qwen3.5-2B, one rep). Runs INSIDE the server's usual image
# with -v my_volume:/data -v fork:/code.
# usage: campaign_static_fill.sh SERVER     SERVER = apl18 | des02 | apl11
#
# Hook-gated sustrel: unlocked through load/warm-up; after the FIRST scheduler step
# from the hook, measure the sustained SM clock and lock FRAC x sustained (never a
# fixed delay). 10 s idle between executions; clocks + power limit reset after every
# run. Dummy alpaca b64 then dummy longbench b64 are run first for each cap/dataset
# (warm-up; discarded). Existing complete results are reused, not rerun.
#
#   apl11: 75/70/65/60 -> /code/static_apl11  (80/85/90/95 already stored)
#   apl18: 95..60 step 5 -> /code/static_apl18; also reuse stored sustrel_90 from
#          grokbot_c4 (alpaca/longbench b8,b64,b256 o500) and grokbot_c5 (both o2000)
#   des02: 75/70/65/60 -> /code/static_des02  (80/85/90/95 already stored)
# Workload args match the stored baselines/statics of each server (campaign_h5.sh).
set -u
SERVER="$1"; SRC=/data/fly-dvfs
case "$SERVER" in
  apl18) ROOT=/code/static_apl18; CAPS="95 90 85 80 75 70 65 60" ;;
  des02) ROOT=/code/static_des02; CAPS="75 70 65 60" ;;
  apl11) ROOT=/code/static_apl11; CAPS="75 70 65 60" ;;
  *) echo "bad server"; exit 2 ;;
esac
STATUS=$ROOT/campaign_fill_status.txt
mkdir -p "$ROOT"
exec > >(tee -a "$ROOT/campaign_fill.log") 2>&1
echo "static fill $SERVER caps=$CAPS start $(date -Is)"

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
reset_gpu() { nvidia-smi -rgc >/dev/null 2>&1; nvidia-smi -rmc >/dev/null 2>&1; nvidia-smi -pl "$DEFAULT_W" >/dev/null 2>&1; nvidia-smi --query-gpu=power.limit,clocks.sm,clocks.mem --format=csv,noheader; }
fix_owner() { [ -n "${HOST_UID:-}" ] && chown -R "$HOST_UID" "$ROOT" 2>/dev/null; }
trap 'reset_gpu; fix_owner; echo "trap reset $(date -Is)"' EXIT
nvidia-smi --query-gpu=name,driver_version,power.limit,power.default_limit,clocks.sm,clocks.max.sm --format=csv | tee "$ROOT/gpu_start_fill.csv"

has_result() {
  local out="$1"
  [ -d "$out/bench" ] && find "$out/bench" -name 'batch_*_result.json' 2>/dev/null | grep -q .
}

# Stored 5090 sustrel_90 already scored in h5 tables (c4 core + c5 o2000). Do not rerun.
stored_apl18_90() {
  local name="$1"
  case "$name" in
    alpaca_b8|alpaca_b64|alpaca_b256|longbench_b64|longbench_b256|alpaca_b256_o2000|longbench_b256_o2000) return 0 ;;
    *) return 1 ;;
  esac
}

build_cmd() {  # ds b o out -> CMD array
  local ds=$1 b=$2 o=$3 out=$4 ml
  CMD=()
  if [ "$SERVER" = des02 ]; then
    CMD=(env OUTPUT_DIR="$out/bench" bash -c 'exec bash <(sed "s|^export PYTHONPATH=|export PYTHONPATH=\${PYTHONPATH:+\$PYTHONPATH:}|" "$0")' "$SRC/TokenPowerBench/${ds}_b${b}_o${o}.sh")
    echo "${ds}_b${b}_o${o}" > "$out/case.txt"
  elif [ "$SERVER" = apl18 ]; then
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
  local out="$ROOT/sustrel_$pct/2B/$name" sock=/tmp/grokbot_static_fill.sock
  mkdir -p "$out/bench"
  if [ "$SERVER" = apl18 ] && [ "$pct" = 90 ] && stored_apl18_90 "$name"; then
    if [[ "$name" == *_o2000 ]]; then src="grokbot_c5/sustrel_90/2B_${name}"; else src="grokbot_c4/sustrel_90/2B_${name}_o500"; fi
    printf '%s\n' "reused stored 5090 sustrel_90 $name (not rerun)." \
      "source: /data/fly-dvfs-grokbot/trial_results/${src}" > "$out/REUSED.txt"
    echo "SKIP reused stored sustrel_90 $name $(date -Is)" | tee -a "$STATUS"
    fix_owner
    return 0
  fi
  if has_result "$out"; then
    echo "SKIP existing result sustrel_$pct $name $(date -Is)" | tee -a "$STATUS"
    return 0
  fi
  build_cmd "$ds" "$b" "$o" "$out"
  printf '%q ' "${CMD[@]}" > "$out/cmd.txt"; echo >> "$out/cmd.txt"
  reset_gpu > "$out/gpu_before.txt"
  echo "START sustrel_$pct $name $(date -Is)" | tee -a "$STATUS"
  python /code/scripts/grokbot/hook_cap_logger.py "$sock" "$out" "$frac" > "$out/logger.log" 2>&1 &
  local lp=$!
  sleep 2
  ( export PYTHONPATH=/code/snap_h2/flydvfs/hook FLYDVFS_HOOK_SOCK="$sock"; "${CMD[@]}" ) > "$out/run.log" 2>&1 || rc=$?
  kill -TERM $lp 2>/dev/null; wait $lp 2>/dev/null
  reset_gpu > "$out/gpu_after.txt"
  echo "END sustrel_$pct $name exit=$rc $(grep rows= "$out/logger_info.txt" 2>/dev/null) cap=[$(grep applied "$out/cap.txt" 2>/dev/null | cut -d' ' -f3-)] $(date -Is)" | tee -a "$STATUS"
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
echo "static fill $SERVER end $(date -Is)" | tee -a "$STATUS"
fix_owner
