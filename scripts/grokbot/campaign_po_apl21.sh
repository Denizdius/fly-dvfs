#!/bin/bash
# grokbot phase-oracle campaign on apl21 (RTX PRO 6000 Blackwell, 2 GPUs: only GPU 0 is used and touched), Qwen3.5-2B, one rep.
# Runs INSIDE fly-dvfs:latest (== dvfs:latest) with -v my_volume:/data -v fork:/code.
# usage: campaign_po_apl21.sh [full|sanity]   (sanity: alpaca b64 o500 at pf 85 / dec 80, output under po_logs_apl21/sanity)
# Controller: /code/snap_po (flydvfs_po): fixed prefill cap + fixed decode cap per shape, switched by the hook's prefill detection
# (h5 rule; back to the decode cap 0.3 s after the last prefill step), no search. Capping starts at the first vLLM scheduler step;
# model load and warm-up stay at 100%. Caps are % of the MAX clock 2430 MHz (never of sustained).
# Workload args = campaign_static_apl21*.sh / campaign_h5.sh apl21 (apl18-style: gpu-memory-utilization 0.85, --save-gpu-usage).
# Arms: scripts/grokbot/arms_po_apl21.txt. 10 s idle between executions; clocks + power limit reset after every run.
set -u
MODE="${1:-full}"; SRC=/data/fly-dvfs; ROOT=/code/po_logs_apl21; MAXMHZ=2430
[ "$MODE" = sanity ] && ROOT=$ROOT/sanity
mkdir -p "$ROOT"; STATUS="$ROOT/campaign_status.txt"
exec > >(tee -a "$ROOT/campaign.log") 2>&1
echo "phase-oracle campaign apl21 $MODE start $(date -Is)"
mkdir -p /root/.cache/tokenpowerbench/longbench
[ -s /data/fly-dvfs-grokbot/cache/longbench/data.zip ] && cp /data/fly-dvfs-grokbot/cache/longbench/data.zip /root/.cache/tokenpowerbench/longbench/data.zip && sha256sum /root/.cache/tokenpowerbench/longbench/data.zip
set +u; source "$SRC/TokenPowerBench/.venv/bin/activate"; set -u
export PYTHONUNBUFFERED=1 CUDA_VISIBLE_DEVICES=0 PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True
mkdir -p /data/fly-dvfs-grokbot/work; cd /data/fly-dvfs-grokbot/work
PYTHONPATH=/code/snap_po python -c 'import flydvfs_po, pynvml; print("po at", flydvfs_po.__file__)'
nvidia-smi -i 0 -pm 1 >/dev/null 2>&1
DEFAULT_W=$(nvidia-smi -i 0 --query-gpu=power.default_limit --format=csv,noheader,nounits | awk '{printf "%d", $1 + 0.5}')
reset_gpu() { nvidia-smi -i 0 -pm 1 >/dev/null 2>&1; nvidia-smi -i 0 -rgc >/dev/null 2>&1; nvidia-smi -i 0 -rmc >/dev/null 2>&1; nvidia-smi -i 0 -pl "$DEFAULT_W" >/dev/null 2>&1; nvidia-smi -i 0 --query-gpu=persistence_mode,power.limit,clocks.sm,clocks.mem --format=csv,noheader; }
fix_owner() { [ -n "${HOST_UID:-}" ] && { chown -R "$HOST_UID" "$ROOT" 2>/dev/null; chown "$HOST_UID" /code/po_logs_apl21 2>/dev/null; }; }
trap 'reset_gpu; fix_owner; echo "trap reset $(date -Is)"' EXIT
nvidia-smi -i 0 --query-gpu=name,driver_version,persistence_mode,power.limit,power.default_limit,clocks.sm,clocks.max.sm --format=csv | tee "$ROOT/gpu_start.csv"
run_one() {  # name dataset batch out_tokens pf_pct dec_pct
  local name=$1 ds=$2 b=$3 o=$4 pf=$5 dc=$6 rc=0 out="$ROOT/2B/$1" ml
  mkdir -p "$out/bench"
  while [ -n "$(nvidia-smi -i 0 --query-compute-apps=pid --format=csv,noheader)" ]; do   # never run next to another process on GPU 0
    echo "PAUSE GPU0 busy (other process) before $name $(date -Is)" | tee -a "$STATUS"; sleep 60
  done
  ml=2048; [ "$ds" = alpaca ] && [ "$o" -gt 500 ] && ml=4096; [ "$ds" = longbench ] && ml=14848
  CMD=(tokenpowerbench --model "$SRC/TokenPowerBench/Qwen3.5-2B" --dataset "$ds" --num-samples 1024 --batch-sizes "$b" --output-tokens "$o"
    --max-model-len "$ml" --tensor-parallel-size 1 --gpu-memory-utilization 0.85 --seed 42 --language-model-only
    --monitor gpu_only --save-gpu-usage --output-dir "$out/bench")
  if [ "$ds" = alpaca ]; then CMD+=(--dataset-path "$SRC/TokenPowerBench/alpaca.jsonl"); else CMD+=(--min-words 800 --max-words 6000); fi
  echo "${ds}_b${b}_o${o}" > "$out/case.txt"; echo "pf_pct=$pf dec_pct=$dc max_mhz=$MAXMHZ" > "$out/arm.txt"
  printf '%q ' "${CMD[@]}" > "$out/cmd.txt"; echo >> "$out/cmd.txt"
  reset_gpu > "$out/gpu_before.txt"
  echo "START po $name pf=$pf dec=$dc $(date -Is)" | tee -a "$STATUS"
  ( export PYTHONPATH=/code/snap_po${PYTHONPATH:+:$PYTHONPATH}; python -u -m flydvfs_po --out "$out" --gpu 0 --pf-pct "$pf" --dec-pct "$dc" --max-mhz $MAXMHZ -- "${CMD[@]}" ) > "$out/run.log" 2>&1 || rc=$?
  reset_gpu > "$out/gpu_after.txt"
  local sm=$(python3 -c "import json;d=json.load(open('$out/po_summary.json'));print('pf=%s dec=%s MHz sw=%s waves=%s phase=%s gen=%ss/%sJ'%(d.get('pf_mhz'),d.get('dec_mhz'),d.get('switches'),d.get('n_waves'),d.get('phase_time_s'),d.get('gen_window_s'),d.get('gen_window_energy_j')))" 2>/dev/null)
  echo "END po $name exit=$rc $sm $(date -Is)" | tee -a "$STATUS"; fix_owner
  sleep 10   # rest: GPU idle between executions
}
if [ "$MODE" = sanity ]; then
  run_one sanity_alpaca_b64 alpaca 64 500 85 80
else
  while read -r name ds b o pf dc; do
    [[ -z "$name" || "$name" == \#* ]] && continue
    run_one "$name" "$ds" "$b" "$o" "$pf" "$dc"
  done < /code/scripts/grokbot/arms_po_apl21.txt
fi
echo "phase-oracle campaign apl21 $MODE end $(date -Is)" | tee -a "$STATUS"
