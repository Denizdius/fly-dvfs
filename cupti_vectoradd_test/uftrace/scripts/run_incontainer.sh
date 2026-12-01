#!/bin/bash
# Run all arms by docker exec into an already-running dvfs:latest container.
# usage: bash run_incontainer.sh CONTAINER TAG [RUNS]
# Does not build images or start new containers.
# Continuous arms use vector_add_pm_sampling; on/off arms use vector_add_pm_sampling_onoff.
# Iteration count (100000) and 5 s on/off are compiled into the binaries.
set -u
CTR="${1:?container}"; TAG="${2:?host tag}"
HERE="$(cd "$(dirname "$0")/.." && pwd)"
IDLE_S=${IDLE_S:-5}; REST_S=${REST_S:-10}
RES="$HERE/../uftrace_results/$TAG"
SCR=/tmp/vadd_uftrace_$TAG
BIN=/work/uftrace/bin/$TAG
mkdir -p "$RES" "$SCR"
log() { echo "[$(date '+%F %T %Z')] $*" | tee -a "$RES/runner.log"; }

# Host-side sanity: no foreign compute apps. Our long-lived container is expected.
apps=$(nvidia-smi --query-compute-apps=pid,process_name --format=csv,noheader)
log "precheck compute_apps: ${apps:-none}"
if [ -n "$apps" ]; then
  log "ABORT: unexpected compute process"; nvidia-smi; exit 3
fi
docker inspect "$CTR" >/dev/null 2>&1 || { log "ABORT: container $CTR not running"; exit 3; }

# Persistence is already on; 4070 Ti cannot reset clocks. Record GPU setup only.
docker exec "$CTR" bash -lc 'nvidia-smi -q | grep -i -E "Persistence Mode|Product Name"; nvcc --version | tail -2; uftrace --version | head -1' > "$RES/gpu_setup.txt" 2>&1
cat "$RES/gpu_setup.txt" >> "$RES/runner.log"

UF='uftrace record --force --no-event --match=regex -F cupti.* -F cuda.* -F __cuda.* -F cuLaunchKernel -F cuMemcpy.* -F cuCtxSynchronize'
RUNS="${3:-native_plain,native_uftrace,cupti_plain,cupti_uftrace,onoff_plain,onoff_uftrace}"

first=1
for R in ${RUNS//,/ }; do
  [ $first = 1 ] || { log "rest ${REST_S}s"; sleep "$REST_S"; }; first=0
  apps=$(nvidia-smi --query-compute-apps=pid --format=csv,noheader)
  if [ -n "$apps" ]; then log "ABORT before $R: compute app present"; exit 3; fi
  case $R in
    native_*) EXE=vector_add_native;;
    cupti_*)  EXE=vector_add_pm_sampling;;
    onoff_*)  EXE=vector_add_pm_sampling_onoff;;
    *) log "unknown run $R"; exit 2;;
  esac
  DAT=/s/${R}_uftrace.data
  CMD="$BIN/$EXE"
  if [[ $R == *_uftrace ]]; then
    docker exec "$CTR" rm -rf "$DAT"
    CMD="$UF -d $DAT $CMD"
  fi
  mkdir -p "$RES/$R"; rm -f "$RES/$R/stop"
  nvidia-smi --query-gpu=name,driver_version,power.limit,clocks.sm,clocks.mem,clocks.max.sm,temperature.gpu --format=csv > "$RES/$R/nvsmi_before.csv"
  log "== $R start: $CMD"
  docker exec "$CTR" bash -c "
    set -u
    echo CMD $CMD
    $BIN/nvml_logger /r/$R/nvml.csv /r/$R/stop & L=\$!
    sleep $IDLE_S
    echo WALL_START \$(date +%s.%N)
    $CMD
    rc=\$?
    echo EXIT \$rc
    echo WALL_END \$(date +%s.%N)
    sleep $IDLE_S
    touch /r/$R/stop
    wait \$L
    rm -f /r/$R/stop
    if [ -d $DAT ]; then
      uftrace dump --chrome -d $DAT > /r/$R/trace.chrome.json
      uftrace report -d $DAT > /r/$R/uftrace_report.txt 2>&1 || true
      tar -C /s -czf /r/$R/uftrace.data.tgz ${R}_uftrace.data
      echo UFTRACE_JSON_BYTES \$(wc -c < /r/$R/trace.chrome.json)
    fi
    exit \$rc
  " > "$RES/$R/run.log" 2>&1
  rc=$?
  log "== $R end rc=$rc"
  nvidia-smi --query-gpu=name,driver_version,power.limit,clocks.sm,clocks.mem,clocks.max.sm,temperature.gpu --format=csv > "$RES/$R/nvsmi_after.csv"
  if [ -f "$RES/$R/trace.chrome.json" ]; then
    gzip -1 -c "$RES/$R/trace.chrome.json" > "$RES/$R/trace.chrome.json.gz"
    log "chrome json $(du -h "$RES/$R/trace.chrome.json" | cut -f1) gz=$(du -h "$RES/$R/trace.chrome.json.gz" | cut -f1)"
  fi
done
docker exec "$CTR" chown -R "$(id -u):$(id -g)" /r /work/uftrace/bin /s || true
log "== done"
