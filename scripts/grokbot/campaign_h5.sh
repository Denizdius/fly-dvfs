#!/bin/bash
# grokbot h5 campaign (Qwen3.5-2B, one rep). Runs INSIDE the server's usual image with -v my_volume:/data -v fork:/code.
# usage: campaign_h5.sh SERVER [sanity|sanity2]   (sanity: alpaca b64; sanity2: alpaca b256 o2000)     SERVER = apl18 | des02 | apl11 | apl21
# Controller: /code/snap_h5 (flydvfs_h5). Capping starts only at the first vLLM scheduler step (hook);
# model load and warm-up stay at 100%. Workload args are identical to the stored baselines/statics of each server:
#   apl18: campaign_h4.sh args (ratio_logs/2B baselines), apl11: campaign_a100_h4.sh args (h1 baselines + static_apl11),
#   des02: the server's TokenPowerBench/<case>.sh scripts (ratio_logs_des02 + static_des02).
#   apl21 (RTX PRO 6000 Blackwell, 2 GPUs, only GPU 0 is used and touched): same args as campaign_static_apl21*.sh (apl18-style, gpu-mem-util 0.85, --save-gpu-usage).
# Order: dummy alpaca b64 (discarded), alpaca b8..256 o500, dummy longbench b64, longbench b8..256 o500,
#        alpaca b256 o2000, longbench b256 o2000. 10 s idle between executions; clocks + power limit reset after every run.
set -u
# MIDRUN_EDIT_GUARD: bash reads a script incrementally by byte offset, so editing the file while it runs
# can make it re-execute or fail (apl21/des02 gs v3, commit 2048411). The whole body is one brace group that
# bash must parse completely before running it, and the group ends with exit. Launchers also run a per-run copy.
{
SERVER="$1"; MODE="${2:-full}"; SRC=/data/fly-dvfs
case "$SERVER" in apl18) ROOT=/code/h5_logs ;; des02) ROOT=/code/h5_logs_des02 ;; apl11) ROOT=/code/h5_logs_apl11 ;; apl21) ROOT=/code/h5_logs_apl21 ;; *) echo "bad server"; exit 2 ;; esac
[[ "$MODE" == sanity* ]] && ROOT=$ROOT/sanity
mkdir -p "$ROOT"; STATUS="$ROOT/campaign_status.txt"
exec > >(tee -a "$ROOT/campaign.log") 2>&1
echo "h5 campaign $SERVER $MODE start $(date -Is)"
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
PYTHONPATH=/code/snap_h5 python -c 'import flydvfs_h5, pynvml; print("h5 at", flydvfs_h5.__file__)'
GI=""; [ "$SERVER" = apl21 ] && GI="-i 0"   # apl21 has 2 GPUs: only GPU 0 is ours
DEFAULT_W=$(nvidia-smi $GI --query-gpu=power.default_limit --format=csv,noheader,nounits | awk '{printf "%d", $1 + 0.5}')
reset_gpu() { nvidia-smi $GI -pm 1 >/dev/null 2>&1; nvidia-smi $GI -rgc >/dev/null 2>&1; nvidia-smi $GI -rmc >/dev/null 2>&1; nvidia-smi $GI -pl "$DEFAULT_W" >/dev/null 2>&1; nvidia-smi $GI --query-gpu=persistence_mode,power.limit,clocks.sm,clocks.mem --format=csv,noheader; }
fix_owner() { [ -n "${HOST_UID:-}" ] && chown -R "$HOST_UID" "$ROOT" 2>/dev/null; }
trap 'reset_gpu; fix_owner; echo "trap reset $(date -Is)"' EXIT
nvidia-smi --query-gpu=name,driver_version,power.limit,power.default_limit,clocks.sm,clocks.max.sm --format=csv | tee "$ROOT/gpu_start.csv"
build_cmd() {  # ds b o -> CMD array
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
run_one() {  # dataset batch out_tokens name
  local ds=$1 b=$2 o=$3 name=$4 rc=0 out="$ROOT/2B/$4"
  mkdir -p "$out/bench"
  if [ "$SERVER" = apl21 ]; then  # never run next to another user's job on GPU 0
    while [ -n "$(nvidia-smi -i 0 --query-compute-apps=pid --format=csv,noheader)" ]; do echo "PAUSE GPU0 busy (other process) before $name $(date -Is)" | tee -a "$STATUS"; sleep 60; done
  fi
  build_cmd "$ds" "$b" "$o" "$out"
  printf '%q ' "${CMD[@]}" > "$out/cmd.txt"; echo >> "$out/cmd.txt"
  reset_gpu > "$out/gpu_before.txt"
  echo "START h5 $name $(date -Is)" | tee -a "$STATUS"
  ( export PYTHONPATH=/code/snap_h5${PYTHONPATH:+:$PYTHONPATH}; python -u -m flydvfs_h5 --out "$out" -- "${CMD[@]}" ) > "$out/run.log" 2>&1 || rc=$?
  reset_gpu > "$out/gpu_after.txt"
  local sm=$(python3 -c "import json;d=json.load(open('$out/h5_summary.json'));print('D=%s dec=%s(%s,%sp) pf=%s(%s,%s) samp=%s sw=%s gen=%ss/%sJ'%(d.get('D'),d.get('decode_level'),d.get('decode_state'),d.get('decode_pairs'),d.get('prefill_level'),d.get('prefill_mode'),d.get('prefill_state'),d.get('sampling_frac_gen'),d.get('switches'),d.get('gen_window_s'),d.get('gen_window_energy_j')))" 2>/dev/null)
  echo "END h5 $name exit=$rc $sm $(date -Is)" | tee -a "$STATUS"; fix_owner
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
echo "h5 campaign $SERVER $MODE end $(date -Is)" | tee -a "$STATUS"
exit
}   # end MIDRUN_EDIT_GUARD
