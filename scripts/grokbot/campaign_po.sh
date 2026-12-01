#!/bin/bash
# grokbot phase-oracle campaign (des02, Qwen3.5-2B, one rep). Runs INSIDE dvfs:latest with -v my_volume:/data -v fork:/code.
# usage: campaign_po.sh [full|sanity]   (sanity: alpaca b64 o500 at pf 80 / dec 70, output under po_logs_des02/sanity)
# Controller: /code/snap_po (flydvfs_po): fixed prefill cap + fixed decode cap per shape, switched by the hook's
# prefill detection (h5 rule), no search. Capping starts at the first vLLM scheduler step; load and warm-up stay at 100%.
# Workload = the server's TokenPowerBench/<case>.sh scripts (identical to ratio_logs_des02 + static_des02_v2).
# Arms: scripts/grokbot/arms_po_des02.txt. 10 s idle between executions; clocks + power limit reset after every run.
set -u
MODE="${1:-full}"; SRC=/data/fly-dvfs; ROOT=/code/po_logs_des02
[ "$MODE" = sanity ] && ROOT=$ROOT/sanity
mkdir -p "$ROOT"; STATUS="$ROOT/campaign_status.txt"
exec > >(tee -a "$ROOT/campaign.log") 2>&1
echo "phase-oracle campaign des02 $MODE start $(date -Is)"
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
[ -s /data/fly-dvfs-grokbot/cache/longbench/data.zip ] && cp /data/fly-dvfs-grokbot/cache/longbench/data.zip /root/.cache/tokenpowerbench/longbench/data.zip && sha256sum /root/.cache/tokenpowerbench/longbench/data.zip
set +u; source "$SRC/TokenPowerBench/.venv/bin/activate"; set -u
export PYTHONUNBUFFERED=1 CUDA_VISIBLE_DEVICES=0 PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True
mkdir -p /data/fly-dvfs-grokbot/work; cd /data/fly-dvfs-grokbot/work
PYTHONPATH=/code/snap_po python -c 'import flydvfs_po, pynvml; print("po at", flydvfs_po.__file__)'
nvidia-smi -pm 1 >/dev/null 2>&1
DEFAULT_W=$(nvidia-smi --query-gpu=power.default_limit --format=csv,noheader,nounits | awk '{printf "%d", $1 + 0.5}')
reset_gpu() { nvidia-smi -rgc >/dev/null 2>&1; nvidia-smi -rmc >/dev/null 2>&1; nvidia-smi -pl "$DEFAULT_W" >/dev/null 2>&1; nvidia-smi --query-gpu=persistence_mode,power.limit,clocks.sm,clocks.mem --format=csv,noheader; }
fix_owner() { [ -n "${HOST_UID:-}" ] && { chown -R "$HOST_UID" "$ROOT" 2>/dev/null; chown "$HOST_UID" /code/po_logs_des02 2>/dev/null; }; }
trap 'reset_gpu; fix_owner; echo "trap reset $(date -Is)"' EXIT
nvidia-smi --query-gpu=name,driver_version,persistence_mode,power.limit,power.default_limit,clocks.sm,clocks.max.sm --format=csv | tee "$ROOT/gpu_start.csv"
run_one() {  # name dataset batch out_tokens pf_pct dec_pct
  local name=$1 ds=$2 b=$3 o=$4 pf=$5 dc=$6 rc=0 out="$ROOT/2B/$1"
  mkdir -p "$out/bench"
  CMD=(env OUTPUT_DIR="$out/bench" bash -c 'exec bash <(sed "s|^export PYTHONPATH=|export PYTHONPATH=\${PYTHONPATH:+\$PYTHONPATH:}|" "$0")' "$SRC/TokenPowerBench/${ds}_b${b}_o${o}.sh")
  echo "${ds}_b${b}_o${o}" > "$out/case.txt"; echo "pf_pct=$pf dec_pct=$dc" > "$out/arm.txt"
  printf '%q ' "${CMD[@]}" > "$out/cmd.txt"; echo >> "$out/cmd.txt"
  reset_gpu > "$out/gpu_before.txt"
  echo "START po $name pf=$pf dec=$dc $(date -Is)" | tee -a "$STATUS"
  ( export PYTHONPATH=/code/snap_po${PYTHONPATH:+:$PYTHONPATH}; python -u -m flydvfs_po --out "$out" --pf-pct "$pf" --dec-pct "$dc" --max-mhz 3150 -- "${CMD[@]}" ) > "$out/run.log" 2>&1 || rc=$?
  reset_gpu > "$out/gpu_after.txt"
  local sm=$(python3 -c "import json;d=json.load(open('$out/po_summary.json'));print('pf=%s dec=%s MHz sw=%s waves=%s phase=%s gen=%ss/%sJ'%(d.get('pf_mhz'),d.get('dec_mhz'),d.get('switches'),d.get('n_waves'),d.get('phase_time_s'),d.get('gen_window_s'),d.get('gen_window_energy_j')))" 2>/dev/null)
  echo "END po $name exit=$rc $sm $(date -Is)" | tee -a "$STATUS"; fix_owner
  sleep 10   # rest: GPU idle between executions
}
if [ "$MODE" = sanity ]; then
  run_one sanity_alpaca_b64 alpaca 64 500 80 70
else
  while read -r name ds b o pf dc; do
    [[ -z "$name" || "$name" == \#* ]] && continue
    run_one "$name" "$ds" "$b" "$o" "$pf" "$dc"
  done < /code/scripts/grokbot/arms_po_des02.txt
fi
echo "phase-oracle campaign des02 $MODE end $(date -Is)" | tee -a "$STATUS"
