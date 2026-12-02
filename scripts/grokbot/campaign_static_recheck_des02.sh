#!/bin/bash
# grokbot des02 static recheck: same-session test of whether the phase-oracle
# looking worse than the old best static is session drift.
# usage: campaign_static_recheck_des02.sh   (runs INSIDE dvfs:latest with
#   -v my_volume:/data -v fork:/code)
# Caps are % of MAX SM clock 3150 MHz, hook-gated at the first vLLM scheduler
# step (load / warm-up stay at 100%). One rep. No dummies. 10 s rest between
# runs. Persistence on; clock + power-limit reset after every run (reset errors
# tolerated on des02). Workload = the server's TokenPowerBench/<case>.sh scripts
# (identical to ratio_logs_des02, static_des02_v2, po_logs_des02).
#
# Time-budget choice (logged in DECISIONS.md):
#   A 3-shape x (best static + fresh 100% + PO) design is ~75-80 min wall.
#   The requested ~30 min cannot fit longbench_b16 (~12 min/arm) plus the other
#   two. Minimum complete test of the drift hypothesis, kept here, is ~58 min:
#     * all 3 suggested shapes, back-to-back best-static then the same PO pf/dec
#       arm (new static vs old static, and new PO vs new static);
#     * a fresh 100% (observe-only) only on the shortest shape, alpaca_b16, as a
#       baseline-drift probe. The other two reuse the old ratio_logs_des02
#       baseline (Deniz's rule). No dummies, no sustained-clock probe (caps use
#       MAX 3150, same override as static_des02_v2 and the PO campaign).
# Arms, in order:
#   alpaca_b16          static 70% (2205 MHz), 100% observe, PO pf 75 / dec 70
#   alpaca_b256_o2000   static 75% (2355 MHz),              PO pf 70 / dec 75
#   longbench_b16       static 75% (2355 MHz),              PO pf 75 / dec 65
set -u
SRC=/data/fly-dvfs
ROOT=/code/static_recheck_des02
MAXMHZ=3150
STATUS="$ROOT/campaign_status.txt"
mkdir -p "$ROOT"
exec > >(tee -a "$ROOT/campaign.log") 2>&1
echo "static recheck des02 start $(date -Is) max=$MAXMHZ"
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
PYTHONPATH=/code/snap_po python -c 'import flydvfs_po, pynvml; print("po at", flydvfs_po.__file__)' || { echo "FATAL: flydvfs_po not importable"; exit 2; }
python3 -c "import pathlib; p=pathlib.Path('/code/scripts/grokbot/hook_cap_logger_v2.py'); assert p.is_file(), p"
DEFAULT_W=$(nvidia-smi --query-gpu=power.default_limit --format=csv,noheader,nounits | awk '{printf "%d", $1 + 0.5}')
reset_gpu() {
  nvidia-smi -pm 1 >/dev/null 2>&1 || echo "pm failed"
  nvidia-smi -rgc >/dev/null 2>&1 || echo "rgc skipped/failed (expected on des02)"
  nvidia-smi -rmc >/dev/null 2>&1 || echo "rmc skipped/failed"
  nvidia-smi -pl "$DEFAULT_W" >/dev/null 2>&1 || echo "pl skipped/failed"
  nvidia-smi --query-gpu=persistence_mode,power.limit,clocks.sm,clocks.mem --format=csv,noheader
}
fix_owner() { [ -n "${HOST_UID:-}" ] && { chown -R "$HOST_UID" "$ROOT" 2>/dev/null; chown "$HOST_UID" "$(dirname "$ROOT")" 2>/dev/null; }; }
trap 'reset_gpu; fix_owner; echo "trap reset $(date -Is)"' EXIT
nvidia-smi --query-gpu=name,driver_version,persistence_mode,power.limit,power.default_limit,clocks.sm,clocks.max.sm --format=csv | tee "$ROOT/gpu_start.csv"
build_cmd() {  # ds b o out -> CMD
  local ds=$1 b=$2 o=$3 out=$4
  CMD=(env OUTPUT_DIR="$out/bench" bash -c 'exec bash <(sed "s|^export PYTHONPATH=|export PYTHONPATH=\${PYTHONPATH:+\$PYTHONPATH:}|" "$0")' "$SRC/TokenPowerBench/${ds}_b${b}_o${o}.sh")
  echo "${ds}_b${b}_o${o}" > "$out/case.txt"
}
run_static() {  # name ds b o pct
  local name=$1 ds=$2 b=$3 o=$4 pct=$5 rc=0
  local frac out sock lp
  frac=$(awk "BEGIN{printf \"%.2f\", $pct/100}")
  out="$ROOT/2B/${name}/static${pct}"
  sock=/tmp/grokbot_static_recheck.sock
  mkdir -p "$out/bench"
  build_cmd "$ds" "$b" "$o" "$out"
  echo "kind=static pct=$pct frac=$frac ref=$MAXMHZ" > "$out/arm.txt"
  printf '%q ' "${CMD[@]}" > "$out/cmd.txt"; echo >> "$out/cmd.txt"
  reset_gpu > "$out/gpu_before.txt"
  echo "START static $name pct=$pct $(date -Is)" | tee -a "$STATUS"
  rm -f "$sock"
  python /code/scripts/grokbot/hook_cap_logger_v2.py "$sock" "$out" "$frac" "$MAXMHZ" > "$out/logger.log" 2>&1 &
  lp=$!
  sleep 2
  ( export PYTHONPATH=/code/snap_h2/flydvfs/hook FLYDVFS_HOOK_SOCK="$sock"; "${CMD[@]}" ) > "$out/run.log" 2>&1 || rc=$?
  kill -TERM $lp 2>/dev/null; wait $lp 2>/dev/null
  reset_gpu > "$out/gpu_after.txt"
  echo "END static $name pct=$pct exit=$rc cap=[$(grep -E 'issued |observe ' "$out/cap.txt" 2>/dev/null | tr '\n' ';')] $(date -Is)" | tee -a "$STATUS"
  fix_owner
  sleep 10
}
run_base() {  # name ds b o   (observe-only 100%, no clock lock)
  local name=$1 ds=$2 b=$3 o=$4 rc=0
  local out sock lp
  out="$ROOT/2B/${name}/base100"
  sock=/tmp/grokbot_static_recheck.sock
  mkdir -p "$out/bench"
  build_cmd "$ds" "$b" "$o" "$out"
  echo "kind=base pct=100 frac=1.0 observe-only" > "$out/arm.txt"
  printf '%q ' "${CMD[@]}" > "$out/cmd.txt"; echo >> "$out/cmd.txt"
  reset_gpu > "$out/gpu_before.txt"
  echo "START base100 $name $(date -Is)" | tee -a "$STATUS"
  rm -f "$sock"
  python /code/scripts/grokbot/hook_cap_logger_v2.py "$sock" "$out" 1.0 "$MAXMHZ" > "$out/logger.log" 2>&1 &
  lp=$!
  sleep 2
  ( export PYTHONPATH=/code/snap_h2/flydvfs/hook FLYDVFS_HOOK_SOCK="$sock"; "${CMD[@]}" ) > "$out/run.log" 2>&1 || rc=$?
  kill -TERM $lp 2>/dev/null; wait $lp 2>/dev/null
  reset_gpu > "$out/gpu_after.txt"
  echo "END base100 $name exit=$rc $(date -Is)" | tee -a "$STATUS"
  fix_owner
  sleep 10
}
run_po() {  # name ds b o pf dec
  local name=$1 ds=$2 b=$3 o=$4 pf=$5 dc=$6 rc=0
  local out="$ROOT/2B/${name}/po_${pf}_${dc}"
  mkdir -p "$out/bench"
  build_cmd "$ds" "$b" "$o" "$out"
  echo "kind=po pf_pct=$pf dec_pct=$dc ref=$MAXMHZ" > "$out/arm.txt"
  printf '%q ' "${CMD[@]}" > "$out/cmd.txt"; echo >> "$out/cmd.txt"
  reset_gpu > "$out/gpu_before.txt"
  echo "START po $name pf=$pf dec=$dc $(date -Is)" | tee -a "$STATUS"
  ( export PYTHONPATH=/code/snap_po${PYTHONPATH:+:$PYTHONPATH}; python -u -m flydvfs_po --out "$out" --pf-pct "$pf" --dec-pct "$dc" --max-mhz "$MAXMHZ" -- "${CMD[@]}" ) > "$out/run.log" 2>&1 || rc=$?
  reset_gpu > "$out/gpu_after.txt"
  local sm
  sm=$(python3 -c "import json;d=json.load(open('$out/po_summary.json'));print('pf=%s dec=%s MHz sw=%s waves=%s gen=%ss/%sJ'%(d.get('pf_mhz'),d.get('dec_mhz'),d.get('switches'),d.get('n_waves'),d.get('gen_window_s'),d.get('gen_window_energy_j')))" 2>/dev/null)
  echo "END po $name pf=$pf dec=$dc exit=$rc $sm $(date -Is)" | tee -a "$STATUS"
  fix_owner
  sleep 10
}

# short shape first (all 3 arms), then the +19% outlier, then longbench
run_static alpaca_b16        alpaca    16  500 70
run_base   alpaca_b16        alpaca    16  500
run_po     alpaca_b16        alpaca    16  500 75 70
run_static alpaca_b256_o2000 alpaca   256 2000 75
run_po     alpaca_b256_o2000 alpaca   256 2000 70 75
run_static longbench_b16     longbench 16  500 75
run_po     longbench_b16     longbench 16  500 75 65

echo "static recheck des02 end $(date -Is)" | tee -a "$STATUS"
