#!/bin/bash
# Host-side runner. usage: bash uftrace/scripts/run_uftrace.sh HOST_TAG [RUNS]
# HOST_TAG: apl11_a100 | des03_rtx4070ti | des02_rtx4070ti
# Default RUNS: native_plain,native_uftrace,cupti_plain,cupti_uftrace,onoff_plain,onoff_uftrace
# One rep, 10 s rest, 5 s idle before/after, NVML 100 ms as a separate CSV.
# uftrace: record --force --no-event, regex filters cupti.* cuda.* __cuda.* cuLaunchKernel cuMemcpy.* cuCtxSynchronize
# Continuous arms use vector_add_pm_sampling; on/off arms use vector_add_pm_sampling_onoff.
# Iteration count (100000) and 5 s on/off are compiled into the binaries.
# Persistence on via privileged one-shot; A100 also nvidia-smi -rgc. No clock/power caps.
set -u
TAG="${1:?host tag}"; RUNS="${2:-native_plain,native_uftrace,cupti_plain,cupti_uftrace,onoff_plain,onoff_uftrace}"
HERE="$(cd "$(dirname "$0")/.." && pwd)"          # .../cupti_vectoradd_test/uftrace
# Existing image name kept so this script does not try to build a new one.
IMAGE=grokbot_vadd_uftrace:13.2.1
IDLE_S=${IDLE_S:-5}; REST_S=${REST_S:-10}
RES="$HERE/../uftrace_results/$TAG"; BIN="$HERE/bin/$TAG"; SCR=/tmp/vadd_uftrace_$TAG
mkdir -p "$RES" "$SCR"
log() { echo "[$(date '+%F %T %Z')] $*" | tee -a "$RES/runner.log"; }
WORK="$(cd "$HERE/.." && pwd)"   # cupti_vectoradd_test
dr() {
  local name="$1"; shift
  docker run --rm --name "$name" --gpus all --ipc=host \
    -v "$WORK":/work -v "$RES":/r -v "$SCR":/s -w /work/uftrace \
    "$IMAGE" "$@"
}
precheck() {
  local apps ctrs others
  apps=$(nvidia-smi --query-compute-apps=pid --format=csv,noheader | wc -l); ctrs=$(docker ps -q | wc -l)
  others=$(w -h | awk '{print $1}' | sort -u | grep -v -E '^(<user>|<user>|tensorhive|tensorhi|student)$' | tr '\n' ' ')
  # student: leftover local gnome session on des0* (idle, Type-G display only). Allowed when no compute apps.
  log "precheck: compute_apps=$apps containers=$ctrs other_users='${others}'"
  [ "$apps" = 0 ] && [ "$ctrs" = 0 ] && [ -z "$others" ]
}
precheck || { log "ABORT: GPU/host not free"; w; docker ps; nvidia-smi; exit 3; }
log "== image"
if ! docker image inspect "$IMAGE" >/dev/null 2>&1; then
  log "ABORT: image $IMAGE is not present; will not build a new image"
  exit 3
fi
log "== gpu setup"
docker run --rm --name vadd_uftrace_setup_$TAG --privileged --gpus all "$IMAGE" bash -c '
  nvidia-smi -pm 1; echo pm_exit=$?
  if nvidia-smi --query-gpu=name --format=csv,noheader | grep -q A100; then nvidia-smi -rgc; echo rgc_exit=$?; fi
  nvidia-smi -q | grep -i -E "Persistence Mode|Product Name"' > "$RES/gpu_setup.txt" 2>&1
cat "$RES/gpu_setup.txt" >> "$RES/runner.log"
log "== build"; dr vadd_uftrace_build_$TAG bash scripts/build.sh "/work/uftrace/bin/$TAG" >> "$RES/runner.log" 2>&1 || { log "build failed"; exit 1; }

UF_FILTERS=(--match=regex -F 'cupti.*' -F 'cuda.*' -F '__cuda.*' -F 'cuLaunchKernel' -F 'cuMemcpy.*' -F 'cuCtxSynchronize')

first=1
for R in ${RUNS//,/ }; do
  [ $first = 1 ] || { log "rest ${REST_S}s"; sleep "$REST_S"; }; first=0
  precheck || { log "ABORT before $R: GPU/host not free"; exit 3; }
  case $R in
    native_*) EXE=vector_add_native;;
    cupti_*)  EXE=vector_add_pm_sampling;;
    onoff_*)  EXE=vector_add_pm_sampling_onoff;;
    *) log "unknown run $R"; exit 2;;
  esac
  CMD="/work/uftrace/bin/$TAG/$EXE"
  DAT=/s/${R}_uftrace.data
  if [[ $R == *_uftrace ]]; then
    rm -rf "$SCR/${R}_uftrace.data"
    CMD="uftrace record --force --no-event -d $DAT ${UF_FILTERS[*]} $CMD"
  fi
  O=/r/$R; mkdir -p "$RES/$R"; rm -f "$RES/$R/stop"
  nvidia-smi --query-gpu=name,driver_version,power.limit,clocks.sm,clocks.mem,clocks.max.sm,temperature.gpu --format=csv > "$RES/$R/nvsmi_before.csv"
  log "== $R start: $CMD"
  dr vadd_uftrace_${R}_$TAG bash -c "
    set -u; echo \"image $IMAGE\"; nvcc --version | tail -1; uftrace --version 2>&1 | head -1
    echo CMD $CMD
    /work/uftrace/bin/$TAG/nvml_logger $O/nvml.csv $O/stop & L=\$!
    sleep $IDLE_S; echo WALL_START \$(date +%s.%N)
    bash -c \"$CMD\"; rc=\$?; echo EXIT \$rc; echo WALL_END \$(date +%s.%N)
    sleep $IDLE_S; touch $O/stop; wait \$L; rm -f $O/stop
    if [ -d $DAT ]; then
      uftrace dump --chrome -d $DAT > $O/trace.chrome.json
      uftrace report -d $DAT > $O/uftrace_report.txt 2>&1 || true
      tar -C /s -czf $O/uftrace.data.tgz ${R}_uftrace.data
      echo UFTRACE_JSON_BYTES \$(wc -c < $O/trace.chrome.json)
    fi
    exit \$rc" > "$RES/$R/run.log" 2>&1
  rc=$?; log "== $R end rc=$rc"
  nvidia-smi --query-gpu=name,driver_version,power.limit,clocks.sm,clocks.mem,clocks.max.sm,temperature.gpu --format=csv > "$RES/$R/nvsmi_after.csv"
  if [ -f "$RES/$R/trace.chrome.json" ]; then
    gzip -1 -c "$RES/$R/trace.chrome.json" > "$RES/$R/trace.chrome.json.gz"
    log "chrome json $(du -h "$RES/$R/trace.chrome.json" | cut -f1) (gz $(du -h "$RES/$R/trace.chrome.json.gz" | cut -f1))"
  fi
done
dr vadd_uftrace_chown_$TAG chown -R "$(id -u):$(id -g)" /r /work/uftrace/bin /s || true
log "== done"
