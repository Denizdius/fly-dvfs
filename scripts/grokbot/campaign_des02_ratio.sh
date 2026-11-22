#!/bin/bash
# grokbot des02 (RTX 4070 Ti) Qwen3.5-2B ratio / static / h3 campaign. Runs INSIDE image dvfs (-v my_volume:/data -v fork:/code).
# usage: campaign_des02_ratio.sh p12 | h3
#   p12: arm base (observe-only, hook_cap_logger, no clocks touched) -> /code/ratio_logs_des02/2B/<name>
#        then sustrel 0.95, 0.90, 0.85, 0.80 (cap only after the FIRST hook step) -> /code/static_des02/sustrel_<pct>/2B/<name>
#   h3:  snap_h3 controller (+ hook_cap_logger as NVML-only power sampler) -> /code/h3_logs_des02/2B/<name>
# Per arm: dummy alpaca b64 (discarded), alpaca b8..256 o500, dummy longbench b64, longbench b8..256 o500, alpaca/longbench b256 o2000.
# Workloads = des02 /data/fly-dvfs/TokenPowerBench/<case>.sh (unchanged args, 1024 samples) with inherited PYTHONPATH kept.
# 10 s idle between executions; clocks + power limit reset after every run (also on failure).
set -u
PHASE="$1"; SRC=/data/fly-dvfs
STATUS=/code/ratio_logs_des02/campaign_status_$PHASE.txt; mkdir -p /code/ratio_logs_des02
exec > >(tee -a /code/ratio_logs_des02/campaign_$PHASE.log) 2>&1
echo "des02 campaign $PHASE start $(date -Is)"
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
mkdir -p /root/.cache/tokenpowerbench/longbench
cp /data/fly-dvfs-grokbot/cache/longbench/data.zip /root/.cache/tokenpowerbench/longbench/data.zip && sha256sum /root/.cache/tokenpowerbench/longbench/data.zip
set +u; source "$SRC/TokenPowerBench/.venv/bin/activate"; set -u
export PYTHONUNBUFFERED=1 CUDA_VISIBLE_DEVICES=0 PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True
mkdir -p /data/fly-dvfs-grokbot/work; cd /data/fly-dvfs-grokbot/work
DEFAULT_W=$(nvidia-smi --query-gpu=power.default_limit --format=csv,noheader,nounits | awk '{printf "%d", $1 + 0.5}')
reset_gpu() { nvidia-smi -rgc >/dev/null 2>&1; nvidia-smi -rmc >/dev/null 2>&1; nvidia-smi -pl "$DEFAULT_W" >/dev/null 2>&1; nvidia-smi --query-gpu=power.limit,clocks.sm,clocks.mem --format=csv,noheader; }
trap 'reset_gpu; echo "trap reset $(date -Is)"' EXIT
nvidia-smi --query-gpu=name,driver_version,power.limit,power.default_limit,clocks.sm,clocks.mem --format=csv | tee /code/ratio_logs_des02/gpu_start_$PHASE.csv
run_one() {  # arm root case outname
  local arm=$1 root=$2 case=$3 name=$4 rc=0 out="$2/$4" sock=/tmp/grokbot_des02.sock
  mkdir -p "$out"
  local cmd=(env OUTPUT_DIR="$out/bench" bash -c 'exec bash <(sed "s|^export PYTHONPATH=|export PYTHONPATH=\${PYTHONPATH:+\$PYTHONPATH:}|" "$0")' "$SRC/TokenPowerBench/$case.sh")
  echo "$case" > "$out/case.txt"
  reset_gpu > "$out/gpu_before.txt"
  echo "START $arm $name $(date -Is)" | tee -a "$STATUS"
  local frac=1.0; [[ $arm == sustrel_* ]] && frac=$(awk "BEGIN{print ${arm#sustrel_}/100}")
  local lo="$out"; [ "$arm" = h3 ] && lo="$out/sampler"   # h3: logger = NVML power sampler only, separate dir
  python /code/scripts/grokbot/hook_cap_logger.py "$sock" "$lo" "$frac" > "$out/logger.log" 2>&1 & local lp=$!
  sleep 2
  if [ "$arm" = h3 ]; then
    ( export PYTHONPATH=/code/snap_h3; python -u -m flydvfs_h3 --out "$out" -- "${cmd[@]}" ) > "$out/run.log" 2>&1 || rc=$?
  else
    ( export PYTHONPATH=/code/snap_h2/flydvfs/hook FLYDVFS_HOOK_SOCK="$sock"; "${cmd[@]}" ) > "$out/run.log" 2>&1 || rc=$?
  fi
  kill -TERM $lp; wait $lp
  reset_gpu > "$out/gpu_after.txt"
  echo "END $arm $name exit=$rc $(grep rows= "$lo/logger_info.txt" 2>/dev/null) cap=[$(grep applied "$lo/cap.txt" 2>/dev/null | cut -d' ' -f3-)] $(date -Is)" | tee -a "$STATUS"
  sleep 10   # rest: GPU idle between executions
}
run_arm() {  # arm root
  for ds in alpaca longbench; do
    run_one $1 $2 ${ds}_b64_o500 dummy_${ds}_b64
    for b in 8 16 32 64 128 256; do run_one $1 $2 ${ds}_b${b}_o500 ${ds}_b${b}; done
  done
  for ds in alpaca longbench; do run_one $1 $2 ${ds}_b256_o2000 ${ds}_b256_o2000; done
}
if [ "$PHASE" = p12 ]; then
  run_arm base /code/ratio_logs_des02/2B
  for p in 95 90 85 80; do run_arm sustrel_$p /code/static_des02/sustrel_$p/2B; done
elif [ "$PHASE" = sanity ]; then
  run_one sustrel_90 /code/static_des02/sanity alpaca_b64_o500 sanity_alpaca_b64
elif [ "$PHASE" = h3 ]; then
  run_arm h3 /code/h3_logs_des02/2B
fi
echo "des02 campaign $PHASE end $(date -Is)" | tee -a "$STATUS"
