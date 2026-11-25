#!/bin/bash
# grokbot h6 campaign (Qwen3.5-2B, one rep). Runs INSIDE the server's usual image
# with -v my_volume:/data -v fork:/code.
# usage: campaign_h6.sh SERVER [sanity|sanity2]
#   SERVER = apl18 | apl11 | des02   (des02 is supported in the script but is not launched by t229u)
# Controller: /code/snap_h6 (flydvfs_h6) — h5 plus best-level EDP memory and back-off.
# Does not overwrite snap_h5 / h5_logs*.
# Capping starts only at the first vLLM scheduler step (hook); model load and CUDA graph
# capture stay at 100%. Dummy warm-up order matches campaign_static_v2.sh:
#   dummy alpaca b64, alpaca b8..256 o500, dummy longbench b64, longbench b8..256 o500,
#   alpaca b256 o2000, longbench b256 o2000.
# 10 s idle between executions. reset_gpu enables persistence mode (-pm 1) and resets
# clocks (-rgc/-rmc) plus the default power limit on every run (clock-reset errors
# tolerated on des02).
set -u
SERVER="$1"; MODE="${2:-full}"; SRC=/data/fly-dvfs
case "$SERVER" in
  apl18) ROOT=/code/h6_logs ;;
  des02) ROOT=/code/h6_logs_des02 ;;
  apl11) ROOT=/code/h6_logs_apl11 ;;
  *) echo "bad server"; exit 2 ;;
esac
[[ "$MODE" == sanity* ]] && ROOT=$ROOT/sanity
mkdir -p "$ROOT"; STATUS="$ROOT/campaign_status.txt"
exec > >(tee -a "$ROOT/campaign.log") 2>&1
echo "h6 campaign $SERVER $MODE start $(date -Is)"

if [ "$SERVER" = des02 ]; then
python3 - << "PY"
from pathlib import Path
path = Path("/usr/local/lib/python3.12/dist-packages/transformers/dependency_versions_table.py")
text = path.read_text(); old = "\"huggingface-hub\": \"huggingface-hub>=1.5.0,<2.0\","
if old in text:
    path.write_text(text.replace(old, "\"huggingface-hub\": \"huggingface-hub>=1.5.0\",", 1))
    for name in ("dependency_versions_table.cpython-312.pyc", "dependency_versions_check.cpython-312.pyc"):
        f = path.parent / "__pycache__" / name
        if f.exists(): f.unlink()
    print("Removed the huggingface-hub upper bound in this container")
PY
fi

mkdir -p /root/.cache/tokenpowerbench/longbench
[ -s /data/fly-dvfs-grokbot/cache/longbench/data.zip ] && cp /data/fly-dvfs-grokbot/cache/longbench/data.zip /root/.cache/tokenpowerbench/longbench/data.zip && sha256sum /root/.cache/tokenpowerbench/longbench/data.zip
set +u; source "$SRC/TokenPowerBench/.venv/bin/activate"; set -u
export PYTHONUNBUFFERED=1 CUDA_VISIBLE_DEVICES=0 PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True
mkdir -p /data/fly-dvfs-grokbot/work; cd /data/fly-dvfs-grokbot/work
PYTHONPATH=/code/snap_h6 python -c 'import flydvfs_h6, pynvml; print("h6 at", flydvfs_h6.__file__)'
DEFAULT_W=$(nvidia-smi --query-gpu=power.default_limit --format=csv,noheader,nounits | awk '{printf "%d", $1 + 0.5}')

reset_gpu() {
  echo "=== reset_gpu $(date -Is) ==="
  nvidia-smi -pm 1; echo "pm_exit=$?"
  if [ "$SERVER" = des02 ]; then
    nvidia-smi -rgc || echo "rgc skipped/failed exit=$?"
    nvidia-smi -rmc || echo "rmc skipped/failed exit=$?"
    nvidia-smi -pl "$DEFAULT_W" || echo "pl skipped/failed exit=$?"
  else
    nvidia-smi -rgc; echo "rgc_exit=$?"
    nvidia-smi -rmc; echo "rmc_exit=$?"
    nvidia-smi -pl "$DEFAULT_W"; echo "pl_exit=$?"
  fi
  nvidia-smi --query-gpu=power.limit,clocks.sm,clocks.mem --format=csv,noheader
}

fix_owner() { [ -n "${HOST_UID:-}" ] && chown -R "$HOST_UID" "$ROOT" 2>/dev/null; }
trap 'reset_gpu; fix_owner; echo "trap reset $(date -Is)"' EXIT
nvidia-smi --query-gpu=name,driver_version,power.limit,power.default_limit,clocks.sm,clocks.max.sm --format=csv | tee "$ROOT/gpu_start.csv"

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

run_one() {  # dataset batch out_tokens name
  local ds=$1 b=$2 o=$3 name=$4 rc=0 out="$ROOT/2B/$4"
  mkdir -p "$out/bench"
  build_cmd "$ds" "$b" "$o" "$out"
  printf '%q ' "${CMD[@]}" > "$out/cmd.txt"; echo >> "$out/cmd.txt"
  reset_gpu > "$out/gpu_before.txt"
  echo "START h6 $name $(date -Is)" | tee -a "$STATUS"
  ( export PYTHONPATH=/code/snap_h6${PYTHONPATH:+:$PYTHONPATH}; python -u -m flydvfs_h6 --out "$out" -- "${CMD[@]}" ) > "$out/run.log" 2>&1 || rc=$?
  reset_gpu > "$out/gpu_after.txt"
  local sm=$(python3 -c "import json;d=json.load(open('$out/h6_summary.json'));print('D=%s dec=%s(%s,best=%s,%sp,bo=%s) pf=%s(%s,%s) samp=%s sw=%s gen=%ss/%sJ'%(d.get('D'),d.get('decode_level'),d.get('decode_state'),d.get('decode_best'),d.get('decode_pairs'),d.get('decode_backoffs'),d.get('prefill_level'),d.get('prefill_mode'),d.get('prefill_state'),d.get('sampling_frac_gen'),d.get('switches'),d.get('gen_window_s'),d.get('gen_window_energy_j')))" 2>/dev/null)
  echo "END h6 $name exit=$rc $sm $(date -Is)" | tee -a "$STATUS"; fix_owner
  sleep 10   # rest: GPU idle between executions
}

if [ "$MODE" = sanity ]; then
  run_one alpaca 64 500 sanity_alpaca_b64
elif [ "$MODE" = sanity2 ]; then
  run_one alpaca 256 2000 sanity_alpaca_b256_o2000
else
  for ds in alpaca longbench; do
    run_one $ds 64 500 dummy_${ds}_b64
    for b in 8 16 32 64 128 256; do run_one $ds $b 500 ${ds}_b${b}; done
  done
  for ds in alpaca longbench; do run_one $ds 256 2000 ${ds}_b256_o2000; done
fi
echo "h6 campaign $SERVER $MODE end $(date -Is)" | tee -a "$STATUS"
