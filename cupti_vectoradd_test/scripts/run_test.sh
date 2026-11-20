#!/bin/bash
# Host-side runner (apl18 / des02). One rep per arm: native then cupti_pm, both in the SAME image.
# Each arm: fresh container grokbot_vadd_<arm>_<host>; NVML logger 20 ms; 10 s idle, workload, 10 s idle.
# Never sets clocks or power limits; checks they are default before and after.
# usage: bash scripts/run_test.sh HOST_TAG   (apl18_rtx5090 | des02_rtx4070ti)
set -u
TAG="${1:?host tag}"; HERE="$(cd "$(dirname "$0")/.." && pwd)"
IMAGE="${IMAGE:-nvcr.io/nvidia/cuda@sha256:44a9504c6dfb50b1241464241b02a93871928f373de6f5a644cf5fe9f080aa63}"   # cuda:13.2.1-devel-ubuntu24.04
IDLE_S=${IDLE_S:-10}; COOL_S=${COOL_S:-30}
BIN="$HERE/bin/$TAG"
busy() { local a c; a=$(nvidia-smi --query-compute-apps=pid --format=csv,noheader | wc -l); c=$(docker ps -q | wc -l); echo "$a $c"; }
read apps ctrs < <(busy); echo "pre-check: compute apps=$apps running containers=$ctrs"; docker ps --format '{{.Names}} {{.Image}} {{.Status}}'
if [ "$apps" != 0 ]; then echo "GPU busy; abort"; nvidia-smi; exit 3; fi
dr() { local name="$1"; shift; docker run --rm --name "$name" --gpus all --cap-add=SYS_ADMIN --ipc=host -v "$HERE":/t -w /t "$IMAGE" "$@"; }
echo "== build $(date -Is)"; dr "grokbot_vadd_build_${TAG}" bash scripts/build.sh "/t/bin/$TAG" || exit 1
for ARM in native cupti_pm; do
  OUT="$HERE/results/$ARM/$TAG"; mkdir -p "$OUT"; rm -f "$OUT/stop"
  EXE=vector_add_native; [ "$ARM" = cupti_pm ] && EXE=vector_add_pm_sampling
  nvidia-smi --query-gpu=name,driver_version,power.limit,power.max_limit,clocks.sm,clocks.mem,clocks.applications.graphics,clocks.applications.memory --format=csv > "$OUT/nvsmi_before.csv"
  echo "== $ARM start $(date -Is)"
  dr "grokbot_vadd_${ARM}_${TAG}" bash -c "
    set -u; O=/t/results/$ARM/$TAG; B=/t/bin/$TAG
    echo \"container $IMAGE\"; nvcc --version | tail -1; ls /usr/local/cuda/lib64/libcupti.so.* 2>/dev/null
    \$B/nvml_logger \$O/nvml.csv \$O/stop & L=\$!
    sleep $IDLE_S; date -Is; echo EXE $EXE
    \$B/$EXE; rc=\$?; echo EXIT \$rc
    sleep $IDLE_S; touch \$O/stop; wait \$L; rm -f \$O/stop; exit \$rc" > "$OUT/run.log" 2>&1
  rc=$?; echo "== $ARM end rc=$rc $(date -Is)"
  nvidia-smi --query-gpu=name,driver_version,power.limit,power.max_limit,clocks.sm,clocks.mem,clocks.applications.graphics,clocks.applications.memory --format=csv > "$OUT/nvsmi_after.csv"
  [ "$ARM" = native ] && sleep "$COOL_S"
done
dr "grokbot_vadd_chown_${TAG}" chown -R "$(id -u):$(id -g)" /t/results /t/bin
echo "== done $(date -Is)"
