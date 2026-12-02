#!/bin/bash
# grokbot LongBench prefill-cap sweep (Qwen3.5-2B, one rep). Runs INSIDE the server's usual image with -v my_volume:/data -v fork:/code.
# usage: campaign_lbsweep.sh SERVER [full|sanity]   SERVER = des02 | apl21
# Arms (scripts/grokbot/arms_lbsweep_<server>.txt): longbench b8 b16 b32 b64 b128 b256 b256_o2000, decode cap = that shape's best static cap
# (static_<server>_v2, % of MAX clock), prefill cap = 90/85/80/75 % of MAX (4 runs per shape) + one discarded dummy.
# Controller: /code/snap_po (flydvfs_po) phase oracle: fixed prefill cap + fixed decode cap, back to the decode cap 0.3 s after the last prefill step;
# capping starts at the first vLLM scheduler step (hook); load and warm-up stay at 100%. pf == dec arms are run anyway (same-session static control).
# Caps are % of the card's MAX SM clock: des02 RTX 4070 Ti 3150 MHz, apl21 RTX PRO 6000 2430 MHz (GPU 0 only).
# LongBench tokenizer: the loader looks for the local dir models/Qwen3.5-2B relative to the benchmark's cwd; we symlink the local model there so no
# huggingface.co call is needed (apl21 longbench_b128 in the h7 run died on DNS). Runs that still hit a DNS error are retried (max 3 attempts).
set -u
SERVER="$1"; MODE="${2:-full}"; ARMSUF="${3:-}"; SRC=/data/fly-dvfs
case "$SERVER" in
  des02) ROOT=/code/lbsweep_logs_des02; MAXMHZ=3150; GI=(); GSEL=""; TOKCWD=/data/fly-dvfs ;;
  apl21) ROOT=/code/lbsweep_logs_apl21; MAXMHZ=2430; GI=(-i 0); GSEL="-i 0"; TOKCWD=/data/fly-dvfs-grokbot/work ;;
  *) echo "bad server (des02 | apl21)"; exit 2 ;;
esac
[ "$MODE" = sanity ] && ROOT=$ROOT/sanity
mkdir -p "$ROOT"; STATUS="$ROOT/campaign_status.txt"
exec > >(tee -a "$ROOT/campaign.log") 2>&1
echo "lbsweep campaign $SERVER $MODE start $(date -Is) max=$MAXMHZ"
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
CACHE=/data/fly-dvfs-grokbot/cache/longbench; ZIP=/root/.cache/tokenpowerbench/longbench/data.zip
mkdir -p /root/.cache/tokenpowerbench/longbench "$CACHE"
[ -s "$CACHE/data.zip" ] && cp "$CACHE/data.zip" "$ZIP" && sha256sum "$ZIP"
set +u; source "$SRC/TokenPowerBench/.venv/bin/activate"; set -u
export PYTHONUNBUFFERED=1 CUDA_VISIBLE_DEVICES=0 PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True
mkdir -p /data/fly-dvfs-grokbot/work "$TOKCWD/models"; cd /data/fly-dvfs-grokbot/work
ln -sfn "$SRC/TokenPowerBench/Qwen3.5-2B" "$TOKCWD/models/Qwen3.5-2B"; ls -l "$TOKCWD/models/"
# preflight: the LongBench tokenizer must load from the local dir with the hub forbidden (same cwd the benchmark uses)
( cd "$TOKCWD"; PYTHONPATH="$SRC${PYTHONPATH:+:$PYTHONPATH}" HF_HUB_OFFLINE=1 python - << "PY"
from tokenpowerbench.compat import allow_huggingface_hub_v2; allow_huggingface_hub_v2()
from transformers import AutoTokenizer
t = AutoTokenizer.from_pretrained("models/Qwen3.5-2B", trust_remote_code=True)
print("PREFLIGHT tokenizer OK offline, vocab", len(t), "encode test", len(t.encode("hello world", add_special_tokens=False)))
PY
) || echo "PREFLIGHT tokenizer FAILED (campaign continues; runs retry on DNS errors)"
PYTHONPATH=/code/snap_po python -c 'import flydvfs_po, pynvml; print("po at", flydvfs_po.__file__)'
nvidia-smi $GSEL -pm 1 >/dev/null 2>&1
DEFAULT_W=$(nvidia-smi $GSEL --query-gpu=power.default_limit --format=csv,noheader,nounits | awk '{printf "%d", $1 + 0.5}')
reset_gpu() { nvidia-smi $GSEL -pm 1 >/dev/null 2>&1; nvidia-smi $GSEL -rgc >/dev/null 2>&1 || echo "rgc skipped/failed (expected on des02)"; nvidia-smi $GSEL -rmc >/dev/null 2>&1; nvidia-smi $GSEL -pl "$DEFAULT_W" >/dev/null 2>&1; nvidia-smi $GSEL --query-gpu=persistence_mode,power.limit,clocks.sm,clocks.mem --format=csv,noheader; }
fix_owner() { [ -n "${HOST_UID:-}" ] && { chown -R "$HOST_UID" "$ROOT" 2>/dev/null; chown "$HOST_UID" "${ROOT%/sanity}" 2>/dev/null; chown -R "$HOST_UID" "$CACHE" 2>/dev/null; }; }
trap 'reset_gpu; fix_owner; echo "trap reset $(date -Is)"' EXIT
nvidia-smi $GSEL --query-gpu=name,driver_version,persistence_mode,power.limit,power.default_limit,clocks.sm,clocks.max.sm --format=csv | tee "$ROOT/gpu_start.csv"
build_cmd() {  # ds b o out -> CMD array
  local ds=$1 b=$2 o=$3 out=$4 ml
  if [ "$SERVER" = des02 ]; then
    CMD=(env OUTPUT_DIR="$out/bench" bash -c 'exec bash <(sed "s|^export PYTHONPATH=|export PYTHONPATH=\${PYTHONPATH:+\$PYTHONPATH:}|" "$0")' "$SRC/TokenPowerBench/${ds}_b${b}_o${o}.sh")
  else
    ml=14848
    CMD=(tokenpowerbench --model "$SRC/TokenPowerBench/Qwen3.5-2B" --dataset "$ds" --num-samples 1024 --batch-sizes "$b" --output-tokens "$o"
      --max-model-len "$ml" --tensor-parallel-size 1 --gpu-memory-utilization 0.85 --seed 42 --language-model-only
      --monitor gpu_only --save-gpu-usage --output-dir "$out/bench" --min-words 800 --max-words 6000)
  fi
}
run_one() {  # name dataset batch out_tokens pf_pct dec_pct
  local name=$1 ds=$2 b=$3 o=$4 pf=$5 dc=$6 rc=0 out="$ROOT/2B/$1" attempt
  mkdir -p "$out"
  for attempt in 1 2 3; do
    rm -rf "$out/bench"; mkdir -p "$out/bench"; rc=0
    while [ -n "$(nvidia-smi $GSEL --query-compute-apps=pid --format=csv,noheader)" ]; do   # never run next to another process on our GPU
      echo "PAUSE GPU busy (other process) before $name $(date -Is)" | tee -a "$STATUS"; sleep 60
    done
    build_cmd "$ds" "$b" "$o" "$out"
    echo "${ds}_b${b}_o${o}" > "$out/case.txt"; echo "pf_pct=$pf dec_pct=$dc max_mhz=$MAXMHZ" > "$out/arm.txt"
    printf '%q ' "${CMD[@]}" > "$out/cmd.txt"; echo >> "$out/cmd.txt"
    reset_gpu > "$out/gpu_before.txt"
    echo "START po $name pf=$pf dec=$dc attempt=$attempt $(date -Is)" | tee -a "$STATUS"
    ( export PYTHONPATH=/code/snap_po${PYTHONPATH:+:$PYTHONPATH}; python -u -m flydvfs_po --out "$out" --gpu 0 --pf-pct "$pf" --dec-pct "$dc" --max-mhz $MAXMHZ -- "${CMD[@]}" ) > "$out/run.log" 2>&1 || rc=$?
    reset_gpu > "$out/gpu_after.txt"
    [ $rc -eq 0 ] && break
    if grep -qiE "name resolution|Temporary failure|Max retries exceeded|Connection(Error| refused)|could not load the Qwen3.5-2B tokenizer" "$out/run.log"; then
      echo "RETRY po $name exit=$rc (network/tokenizer error) attempt=$attempt $(date -Is)" | tee -a "$STATUS"; cp "$out/run.log" "$out/run.log.attempt$attempt"; sleep 30
    else break; fi
  done
  [ -s "$ZIP" ] && [ ! -s "$CACHE/data.zip" ] && cp "$ZIP" "$CACHE/data.zip" && echo "cached LongBench data.zip on the volume ($CACHE)"
  local sm=$(python3 -c "import json;d=json.load(open('$out/po_summary.json'));print('pf=%s dec=%s MHz sw=%s waves=%s phase=%s gen=%ss/%sJ'%(d.get('pf_mhz'),d.get('dec_mhz'),d.get('switches'),d.get('n_waves'),d.get('phase_time_s'),d.get('gen_window_s'),d.get('gen_window_energy_j')))" 2>/dev/null)
  echo "END po $name exit=$rc $sm $(date -Is)" | tee -a "$STATUS"; fix_owner
  sleep 10   # rest: GPU idle between executions
}
if [ "$MODE" = sanity ]; then
  run_one sanity_longbench_b64 longbench 64 500 80 75
else
  while read -r name ds b o pf dc; do
    [[ -z "$name" || "$name" == \#* ]] && continue
    run_one "$name" "$ds" "$b" "$o" "$pf" "$dc"
  done < /code/scripts/grokbot/arms_lbsweep_${SERVER}${ARMSUF:+_$ARMSUF}.txt
fi
echo "lbsweep campaign $SERVER $MODE end $(date -Is)" | tee -a "$STATUS"
