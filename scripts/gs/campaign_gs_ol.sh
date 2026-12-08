#!/bin/bash
# Phase 1d campaign on apl10 / apl21 (2B): copy of campaign_gs_lc.sh for f3ol, controller package snap_gs_ol, with one pinned KV cache size per shape.
# 4 shapes per arm after a dummy; every run's KV cache size goes to $KVLOG and the campaign stops (exit 6) if it is missing, not pinned or different.
# Original header:
# gs campaign (Qwen3.5 2B / 4B / 9B, one rep per arm): GPOEO online golden-section search per phase (snap_gs/flydvfs_gs).
# Runs INSIDE the server's usual image with -v my_volume:/data -v fork:/code (same as campaign_h7.sh, which this copies).
# usage: campaign_gs.sh SERVER [first|full|sanity] [MODELS]   SERVER = apl21 | apl10 | des02; MODELS = e.g. "2B 4B 9B" (default 2B; des02 only has 2B scripts)
# 2026-12-03: logs go to gs_logs_<server>_v2/<model>/<arm>; the short-run memory key now includes the model.
#   sanity: dummy alpaca b64 + alpaca b64 (the second run of the shape reuses the stored cap: G6)
#   first : dummy alpaca b64, alpaca b64, alpaca b8, alpaca b16, longbench b8, longbench b16, longbench b256 o2000
#   o2000 : (des02 rerun, 2026-12-06) one discarded warm-up run (variant off) in $BASE_ROOT/warmup so torch.compile is warm and
#           every arm gets the same KV cache, then alpaca b256 o2000 only for each variant (use GS_VARIANTS="off f3 f135 ...")
#   full  : the h7 order (dummy alpaca b64, alpaca b8..256, dummy longbench b64, longbench b8..256,
#           dummy ruler b64, ruler b8..256 (o128, 16K), then alpaca/longbench o2000). DATASETS env narrows the list.
# Caps are % of the card's MAX SM clock (apl21 RTX PRO 6000 2430 MHz, GPU 0 only; des02 RTX 4070 Ti 3150 MHz).
# Capping starts at the first vLLM scheduler step (hook); model load and warm-up stay at 100 %.
# Short-run memory (G6): $ROOT/gs_memory.json, key = <dataset>_b<batch>_o<out>; a dummy run seeds its shape.
# Workload args, resets, 10 s rest and the GPU-0-busy pause are identical to campaign_h7.sh.
set -u
# MIDRUN_EDIT_GUARD: bash reads a script incrementally by byte offset, so editing the file while it runs
# can make it re-execute or fail (apl21/des02 gs v3, commit 2048411). The whole body is one brace group that
# bash must parse completely before running it, and the group ends with exit. Launchers also run a per-run copy.
{
SERVER="$1"; MODE="${2:-full}"; MODELS="${3:-2B}"; SRC=/data/fly-dvfs
case "$SERVER" in
  des02) ROOT=/code/gs_logs_des02_${GS_LOG_VERSION:-v2}; MAXMHZ=3150; GI="" ;;
  apl21) ROOT=/code/gs_logs_apl21_${GS_LOG_VERSION:-v2}; MAXMHZ=2430; GI="-i 0" ;;   # apl21 has 2 GPUs: only GPU 0 is ours
  apl10) ROOT=/code/gs_logs_apl10_${GS_LOG_VERSION:-v2}; MAXMHZ=1785; GI="-i 0" ;;   # apl10: 1 GPU, H100 NVL, max SM 1785 MHz
  apl18) ROOT=/code/gs_logs_apl18_${GS_LOG_VERSION:-v2}; MAXMHZ=3105; GI="-i 0" ;;   # apl18: 1 GPU, RTX 5090, max SM 3105 MHz
  *) echo "bad server (des02 | apl21 | apl10 | apl18)"; exit 2 ;;
esac
[ "$MODE" = sanity ] && ROOT=$ROOT/sanity
[ "$MODE" = o2000 ] && ROOT=$ROOT/o2000
BASE_ROOT=$ROOT
# GS_VARIANTS (optional, Deniz t450u): space-separated list from "v3 f1 f2 f3 f12 f13 f135 f13all f135a"; each variant runs the whole arm list in
# $BASE_ROOT/<variant>/ with GS_VARIANT exported to the controller. Empty = one pass, v3 behaviour, logs directly in $BASE_ROOT.
VARIANTS="${GS_VARIANTS:-}"
mkdir -p "$ROOT"; STATUS="$ROOT/campaign_status.txt"
exec > >(tee -a "$ROOT/campaign.log") 2>&1
echo "gs campaign $SERVER $MODE models=$MODELS variants=[${VARIANTS:-v3}] start $(date -Is) max=$MAXMHZ"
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
GS_CODE_DIR="${GS_CODE_DIR:-/code/snap_gs_ol}"   # launcher passes the per-run read-only copy (review #1)
PYTHONPATH=$GS_CODE_DIR python -c 'import flydvfs_gs.golden, pynvml; print("gs at", flydvfs_gs.golden.__file__)' || { echo "FATAL: flydvfs_gs not importable"; exit 2; }
DEFAULT_W=$(nvidia-smi $GI --query-gpu=power.default_limit --format=csv,noheader,nounits | awk '{printf "%d", $1 + 0.5}')
# Deniz 2026-12-04: the H100 NVL on apl10 runs at 400 W. Its vBIOS default (310 W) is not used; nvidia-persistenced is masked
# on apl10, so the limit falls back to 310 W on reboot/driver reload: set it, with persistence, before and after every run.
POWER_W=$DEFAULT_W; [ "$SERVER" = apl10 ] && POWER_W=400
power_ok() {  # apl10 only: enforced power limit == POWER_W and persistence on, else log and return 1 (other servers unchanged)
  [ "$SERVER" = apl10 ] || return 0
  local e pm; e=$(nvidia-smi $GI --query-gpu=enforced.power.limit --format=csv,noheader,nounits | awk '{printf "%d", $1 + 0.5}')
  pm=$(nvidia-smi $GI --query-gpu=persistence_mode --format=csv,noheader)
  [ "$e" = "$POWER_W" ] && [ "$pm" = Enabled ] && return 0
  echo "POWER CHECK FAILED enforced=${e} W want=${POWER_W} W persistence=${pm} $(date -Is)" | tee -a "$STATUS"; return 1
}
reset_gpu() {
  nvidia-smi $GI -pm 1 >/dev/null 2>&1 || echo "pm failed"
  nvidia-smi $GI -rgc >/dev/null 2>&1 || echo "rgc skipped/failed (expected on des02)"
  nvidia-smi $GI -rmc >/dev/null 2>&1 || echo "rmc skipped/failed"
  nvidia-smi $GI -pl "$POWER_W" >/dev/null 2>&1 || echo "pl skipped/failed"
  nvidia-smi $GI --query-gpu=persistence_mode,power.limit,clocks.sm,clocks.mem --format=csv,noheader
}
fix_owner() { [ -n "${HOST_UID:-}" ] && { chown -R "$HOST_UID" "$ROOT" 2>/dev/null; chown "$HOST_UID" "$(dirname "$ROOT")" 2>/dev/null; }; }
trap 'reset_gpu; fix_owner; echo "trap reset $(date -Is)"' EXIT
nvidia-smi $GI --query-gpu=name,driver_version,persistence_mode,power.limit,enforced.power.limit,power.default_limit,clocks.sm,clocks.max.sm --format=csv | tee "$ROOT/gpu_start.csv"
# RULER (prefill-heavy, 3rd dataset, Deniz 2026-12-06): 1024 prompts at 16K from TokenPowerBench/scripts/ruler/gen_ruler.sh,
# shapes ruler_b8..b256 with o128, max-model-len 16512 (= 16384 + 128). DATASETS selects the datasets (default all three);
# ruler is dropped with a status line when its prompt file is missing.
DATASETS="${DATASETS:-alpaca longbench ruler}"
RULER_PROMPTS="${RULER_PROMPTS:-$SRC/TokenPowerBench/ruler/prompts/ruler_16384.json}"; RULER_ML="${RULER_ML:-16512}"
if [[ " $DATASETS " == *" ruler "* ]] && [ ! -s "$RULER_PROMPTS" ]; then
  echo "SKIP dataset ruler: no prompt file $RULER_PROMPTS (run TokenPowerBench/scripts/ruler/gen_ruler.sh)" | tee -a "$STATUS"
  DATASETS=$(echo " $DATASETS " | sed 's/ ruler / /; s/^ *//; s/ *$//')
fi
[ -s "$RULER_PROMPTS" ] && sha256sum "$RULER_PROMPTS"
out_of() { [ "$1" = ruler ] && echo 128 || echo 500; }   # shape output tokens per dataset
has_ds() { [[ " $DATASETS " == *" $1 "* ]]; }
build_cmd() {  # ds b o out -> CMD array (uses $MODEL)
  local ds=$1 b=$2 o=$3 out=$4 ml
  if [ "$ds" = ruler ]; then  # same flags as the apl path; also used on des02 (no per-shape script exists for ruler)
    # des02 (12 GB 4070 Ti): match its per-shape scripts, gpu-memory-utilization 0.7 (0.85 fails at startup: only 8.5 GiB free)
    # and /data/fly-dvfs appended to PYTHONPATH at run time (smoke test 2026-12-06: 32 longest prompts, 16354 tokens, exit 0, offline)
    local gmu=0.85 pre=(); [ "$SERVER" = des02 ] && { gmu=0.7; pre=(bash -c 'export PYTHONPATH=${PYTHONPATH:+$PYTHONPATH:}/data/fly-dvfs; exec "$@"' ruler); }
    CMD=("${pre[@]}" tokenpowerbench --model "$SRC/TokenPowerBench/Qwen3.5-$MODEL" --prompts-file "$RULER_PROMPTS" --num-samples 1024 --batch-sizes "$b" --output-tokens "$o"
      --max-model-len "$RULER_ML" --tensor-parallel-size 1 --gpu-memory-utilization "$gmu" --seed 42 --language-model-only
      --monitor gpu_only --save-gpu-usage --output-dir "$out/bench")
    echo "ruler_b${b}_o${o}" > "$out/case.txt"; return 0
  fi
  if [ "$SERVER" = des02 ]; then
    CMD=(env OUTPUT_DIR="$out/bench" bash -c 'exec bash <(sed "s|^export PYTHONPATH=|export PYTHONPATH=\${PYTHONPATH:+\$PYTHONPATH:}|" "$0")' "$SRC/TokenPowerBench/${ds}_b${b}_o${o}.sh")
    echo "${ds}_b${b}_o${o}" > "$out/case.txt"
  else
    ml=2048; [ "$ds" = alpaca ] && [ "$o" -gt 500 ] && ml=4096; [ "$ds" = longbench ] && ml=14848
    CMD=(tokenpowerbench --model "$SRC/TokenPowerBench/Qwen3.5-$MODEL" --dataset "$ds" --num-samples 1024 --batch-sizes "$b" --output-tokens "$o"
      --max-model-len "$ml" --tensor-parallel-size 1 --gpu-memory-utilization 0.85 --seed 42 --language-model-only
      --monitor gpu_only --save-gpu-usage --output-dir "$out/bench")
    if [ "$ds" = alpaca ]; then CMD+=(--dataset-path "$SRC/TokenPowerBench/alpaca.jsonl"); else CMD+=(--min-words 800 --max-words 6000); fi
  fi
}
KVLOG=/code/gs_logs_${SERVER}_p1d_kv.tsv   # shared by all p1d reps
kv_bytes() {  # ds b o -> pinned KV cache bytes = what vLLM chose itself in this server's uncapped 2B run of the shape (logged GiB)
  case "${SERVER}_$1_b$2_o$3" in
    apl10_alpaca_b128_o500|apl10_alpaca_b256_o500|apl10_longbench_b64_o500) echo 78426102825 ;;   # 73.04 GiB
    apl10_alpaca_b64_o500|apl10_alpaca_b256_o2000) echo 78146929951 ;;                             # 72.78 GiB
    apl21_alpaca_b128_o500|apl21_alpaca_b256_o500|apl21_longbench_b64_o500) echo 80337363272 ;;   # 74.82 GiB
    apl21_alpaca_b64_o500|apl21_alpaca_b256_o2000) echo 80058190397 ;;                             # 74.56 GiB
    *) return 1 ;;
  esac
}
kv_check() {  # shape out bytes: log the KV cache tokens of this run, stop if unpinned, missing or not the same as before for this shape
  local shape=$1 out=$2 bytes=$3 tok ref
  tok=$(grep -o 'GPU KV cache size: [0-9,]* tokens' "$out/run.log" | tail -1 | tr -dc 0-9)
  grep -q 'as specified by kv_cache_memory_bytes' "$out/run.log" || { echo "ABORT: KV cache not pinned in $out $(date -Is)" | tee -a "$STATUS"; exit 6; }
  [ -n "$tok" ] || { echo "ABORT: no KV cache size in $out/run.log $(date -Is)" | tee -a "$STATUS"; exit 6; }
  ref=$(awk -F'\t' -v s="$shape" '$1 == s {print $3; exit}' "$KVLOG" 2>/dev/null)
  printf '%s\t%s\t%s\t%s\t%s\n' "$shape" "$bytes" "$tok" "${out#/code/}" "$(date -Is)" >> "$KVLOG"
  echo "KV $shape $tok tokens ($bytes bytes)" | tee -a "$STATUS"
  [ -z "$ref" ] || [ "$ref" = "$tok" ] || { echo "ABORT: KV cache of $shape is $tok tokens, earlier $ref $(date -Is)" | tee -a "$STATUS"; exit 6; }
}
run_one() {  # dataset batch out_tokens name
  local ds=$1 b=$2 o=$3 name=$4 rc=0 out="$ROOT/$MODEL/$4" shape="${MODEL}_${1}_b${2}_o${3}"
  local kvb; kvb=$(kv_bytes "$ds" "$b" "$o") || { echo "ABORT: no KV cache size for $shape" | tee -a "$STATUS"; exit 6; }
  mkdir -p "$out/bench"
  if [ "$SERVER" = apl21 ] || [ "$SERVER" = apl10 ] || [ "$SERVER" = apl18 ]; then  # never run next to another user's job on GPU 0
    while [ -n "$(nvidia-smi -i 0 --query-compute-apps=pid --format=csv,noheader)" ]; do echo "PAUSE GPU0 busy (other process) before $name $(date -Is)" | tee -a "$STATUS"; sleep 60; done
  fi
  build_cmd "$ds" "$b" "$o" "$out"
  printf '%q ' "${CMD[@]}" > "$out/cmd.txt"; echo >> "$out/cmd.txt"
  reset_gpu > "$out/gpu_before.txt"
  power_ok || { echo "ABORT: power limit not ${POWER_W} W before $name" | tee -a "$STATUS"; exit 3; }
  echo "START gs ${VARIANT:-v3} $MODEL $name $(date -Is)" | tee -a "$STATUS"
  ( export PYTHONPATH=$GS_CODE_DIR${PYTHONPATH:+:$PYTHONPATH} GS_VARIANT="${VARIANT:-v3}" GS_KV_CACHE_BYTES="$kvb"; python -u -m flydvfs_gs --out "$out" --max-mhz "$MAXMHZ" --shape "$shape" --memory "$ROOT/gs_memory.json" -- "${CMD[@]}" ) > "$out/run.log" 2>&1 || rc=$?
  reset_gpu > "$out/gpu_after.txt"
  local sm=$(python3 -c "import json;d=json.load(open('$out/gs_summary.json'));p=d['phases'];f=lambda n:'%s %s%%/%sMHz %str %ss'%(p[n]['state'],p[n]['best_measured_pct'],p[n]['best_measured_mhz'],p[n]['n_trials'],p[n]['n_searches']);print('dec=%s pf=%s reuse=%s sw=%s gen=%ss/%sJ'%(f('decode'),f('prefill'),d.get('reuse'),d.get('switches'),d.get('gen_window_s'),d.get('gen_window_energy_j')))" 2>/dev/null)
  echo "END gs ${VARIANT:-v3} $MODEL $name exit=$rc $sm $(date -Is)" | tee -a "$STATUS"; fix_owner
  kv_check "$shape" "$out" "$kvb"; [ -n "${HOST_UID:-}" ] && chown "$HOST_UID" "$KVLOG" 2>/dev/null
  sleep 10   # rest: GPU idle between executions
}
{ [ "$SERVER" = apl10 ] || [ "$SERVER" = apl21 ]; } && [ "$MODE" = full ] && [ "$MODELS" = 2B ] || { echo "this campaign is apl10 / apl21 full 2B only"; exit 2; }
# one uncapped LongBench dummy per rep (data set load, warm-up), in its own folder so it cannot seed an arm's memory
VARIANT=off; MODEL=2B; ROOT=$BASE_ROOT/warmup; mkdir -p "$ROOT"; run_one longbench 64 500 dummy_longbench_b64; ROOT=$BASE_ROOT
for VARIANT in ${VARIANTS:-v3}; do
case "$VARIANT" in v3|f1|f2|f3|f12|f13|f135|f13all|f135a|f135s|f135b|f135sol|f135bol|f3ol|off) ;; *) echo "bad variant $VARIANT" | tee -a "$STATUS"; continue ;; esac
if [ -n "$VARIANTS" ]; then ROOT=$BASE_ROOT/$VARIANT; mkdir -p "$ROOT"; fi
export GS_VARIANT=$VARIANT
echo "VARIANT $VARIANT start root=$ROOT $(date -Is)" | tee -a "$STATUS"
for MODEL in $MODELS; do
if { [ "$SERVER" = apl21 ] || [ "$SERVER" = apl10 ] || [ "$SERVER" = apl18 ]; } && [ ! -d "$SRC/TokenPowerBench/Qwen3.5-$MODEL" ]; then echo "SKIP model $MODEL: no $SRC/TokenPowerBench/Qwen3.5-$MODEL" | tee -a "$STATUS"; continue; fi
run_one alpaca 64 500 dummy_alpaca_b64
for shp in ${GS_SHAPES:-alpaca_b128 alpaca_b256 alpaca_b256_o2000 longbench_b64}; do   # GS_SHAPES (optional) narrows the list
case $shp in
  alpaca_b128) run_one alpaca 128 500 $shp ;;
  alpaca_b256) run_one alpaca 256 500 $shp ;;
  alpaca_b256_o2000) run_one alpaca 256 2000 $shp ;;
  longbench_b64) run_one longbench 64 500 $shp ;;
  *) echo "ABORT: bad shape $shp" | tee -a "$STATUS"; exit 2 ;;
esac
done
done
echo "VARIANT $VARIANT end $(date -Is)" | tee -a "$STATUS"
done
echo "gs campaign $SERVER $MODE end $(date -Is)" | tee -a "$STATUS"
exit
}   # end MIDRUN_EDIT_GUARD
