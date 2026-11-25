#!/bin/bash
# grokbot 9B campaign (Qwen3.5-9B, one rep). Runs INSIDE the server's usual image
# with -v my_volume:/data -v fork:/code.
# (GB-7 copy of campaign_9b.sh with VARIANT=base: uncapped, no hook.)
# usage: campaign_9b_base.sh SERVER base [sanity|sanity2]
#   SERVER  = apl18 | apl11
#   VARIANT = h5 (snap_h5, no memory) | h6 (snap_h6, memory and back-off)
# Capping starts only at the first vLLM scheduler step. Load / CUDA graph capture
# stay at 100%. Dummy order, 10 s rest, and max-model-len match the 2B campaigns
# (context is never shortened). reset_gpu enables persistence mode and resets
# clocks. Results: /code/h5_logs[_apl11]/9B/ or /code/h6_logs[_apl11]/9B/.
# Existing 2B logs are not overwritten.
set -u
SERVER="$1"; VARIANT="$2"; MODE="${3:-full}"; SRC=/data/fly-dvfs
case "$SERVER" in
  apl18) BASE=/code ;;
  apl11) BASE=/code ;;
  *) echo "bad server"; exit 2 ;;
esac
case "$VARIANT" in
  h5) PKG=snap_h5; MOD=flydvfs_h5; SUM=h5_summary.json ;;
  h6) PKG=snap_h6; MOD=flydvfs_h6; SUM=h6_summary.json ;;
  base) PKG=snap_h5; MOD=flydvfs_h5; SUM=none.json ;;  # uncapped baseline: plain tokenpowerbench, no hook/controller
  *) echo "bad variant (h5|h6|base)"; exit 2 ;;
esac
case "$SERVER" in
  apl18) ROOT=/code/${VARIANT}_logs/9B ;;
  apl11) ROOT=/code/${VARIANT}_logs_apl11/9B ;;
esac
[[ "$MODE" == sanity* ]] && ROOT=$ROOT/sanity
mkdir -p "$ROOT"; STATUS="$ROOT/campaign_status.txt"
exec > >(tee -a "$ROOT/campaign.log") 2>&1
echo "${VARIANT} 9B campaign $SERVER $MODE start $(date -Is)"

mkdir -p /root/.cache/tokenpowerbench/longbench
[ -s /data/fly-dvfs-grokbot/cache/longbench/data.zip ] && cp /data/fly-dvfs-grokbot/cache/longbench/data.zip /root/.cache/tokenpowerbench/longbench/data.zip && sha256sum /root/.cache/tokenpowerbench/longbench/data.zip
set +u; source "$SRC/TokenPowerBench/.venv/bin/activate"; set -u
export PYTHONUNBUFFERED=1 CUDA_VISIBLE_DEVICES=0 PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True
mkdir -p /data/fly-dvfs-grokbot/work; cd /data/fly-dvfs-grokbot/work
MODEL="$SRC/TokenPowerBench/Qwen3.5-9B"
if [ ! -d "$MODEL" ]; then
  echo "FATAL: 9B model not found at $MODEL"; exit 2
fi
PYTHONPATH=/code/$PKG python -c "import $MOD, pynvml; print('$MOD at', $MOD.__file__)"
DEFAULT_W=$(nvidia-smi --query-gpu=power.default_limit --format=csv,noheader,nounits | awk '{printf "%d", $1 + 0.5}')

reset_gpu() {
  echo "=== reset_gpu $(date -Is) ==="
  nvidia-smi -pm 1; echo "pm_exit=$?"
  nvidia-smi -rgc; echo "rgc_exit=$?"
  nvidia-smi -rmc; echo "rmc_exit=$?"
  nvidia-smi -pl "$DEFAULT_W"; echo "pl_exit=$?"
  nvidia-smi --query-gpu=power.limit,clocks.sm,clocks.mem --format=csv,noheader
}

fix_owner() { [ -n "${HOST_UID:-}" ] && chown -R "$HOST_UID" "$ROOT" 2>/dev/null; }
trap 'reset_gpu; fix_owner; echo "trap reset $(date -Is)"' EXIT
nvidia-smi --query-gpu=name,driver_version,power.limit,power.default_limit,clocks.sm,clocks.max.sm,memory.total --format=csv | tee "$ROOT/gpu_start.csv"

build_cmd() {  # ds b o out -> CMD array
  local ds=$1 b=$2 o=$3 out=$4 ml
  CMD=()
  ml=2048; [ "$ds" = alpaca ] && [ "$o" -gt 500 ] && ml=4096; [ "$ds" = longbench ] && ml=14848
  if [ "$SERVER" = apl18 ]; then
    CMD=(tokenpowerbench --model "$MODEL" --dataset "$ds" --num-samples 1024 --batch-sizes "$b" --output-tokens "$o"
      --max-model-len "$ml" --tensor-parallel-size 1 --gpu-memory-utilization 0.85 --seed 42 --language-model-only
      --monitor gpu_only --save-gpu-usage --output-dir "$out/bench")
    if [ "$ds" = alpaca ]; then CMD+=(--dataset-path "$SRC/TokenPowerBench/alpaca.jsonl"); else CMD+=(--min-words 800 --max-words 6000); fi
  else
    CMD=(tokenpowerbench --model "$MODEL" --dataset "$ds" --num-samples 1024 --batch-sizes "$b" --output-tokens "$o"
      --max-model-len "$ml" --tensor-parallel-size 1 --gpu-memory-utilization 0.9 --seed 42 --language-model-only
      --monitor gpu_only --output-dir "$out/bench")
    if [ "$ds" = longbench ]; then CMD+=(--min-words 800 --max-words 6000); fi
  fi
}

run_one() {  # dataset batch out_tokens name
  local ds=$1 b=$2 o=$3 name=$4 rc=0 out="$ROOT/$4"
  mkdir -p "$out/bench"
  build_cmd "$ds" "$b" "$o" "$out"
  printf '%q ' "${CMD[@]}" > "$out/cmd.txt"; echo >> "$out/cmd.txt"
  reset_gpu > "$out/gpu_before.txt"
  echo "START ${VARIANT}9B $name $(date -Is)" | tee -a "$STATUS"
  if [ "$VARIANT" = base ]; then
    ( python -u /code/scripts/grokbot/nvml_sampler_gb7.py "$out" & SMI=$!; "${CMD[@]}"; r=$?; kill $SMI; exit $r ) > "$out/run.log" 2>&1 || rc=$?
  else
  ( export PYTHONPATH=/code/$PKG${PYTHONPATH:+:$PYTHONPATH}; python -u -m $MOD --out "$out" -- "${CMD[@]}" ) > "$out/run.log" 2>&1 || rc=$?
  fi
  reset_gpu > "$out/gpu_after.txt"
  local sm=$(python3 -c "import json;d=json.load(open('$out/$SUM'));print('D=%s dec=%s(%s,best=%s,%sp,bo=%s) pf=%s(%s,%s) samp=%s sw=%s gen=%ss/%sJ'%(d.get('D'),d.get('decode_level'),d.get('decode_state'),d.get('decode_best',d.get('decode_level')),d.get('decode_pairs'),d.get('decode_backoffs',''),d.get('prefill_level'),d.get('prefill_mode'),d.get('prefill_state'),d.get('sampling_frac_gen'),d.get('switches'),d.get('gen_window_s'),d.get('gen_window_energy_j')))" 2>/dev/null)
  echo "END ${VARIANT}9B $name exit=$rc $sm $(date -Is)" | tee -a "$STATUS"; fix_owner
  if [ "$rc" -ne 0 ]; then
    echo "WARNING: $name exited $rc" | tee -a "$STATUS"
    # do not change max-model-len or memory util; leave the failure for the report
  fi
  sleep 10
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
echo "${VARIANT} 9B campaign $SERVER $MODE end $(date -Is)" | tee -a "$STATUS"
