#!/bin/bash
# Build vector-add native (if present) + continuous and 5 s on/off PM sampling binaries, with -cudart shared.
set -euo pipefail
HERE="$(cd "$(dirname "$0")/.." && pwd)"; OUT="${1:?bin dir}"; mkdir -p "$OUT"
CUDA=/usr/local/cuda; CUPTI=$CUDA/extras/CUPTI
# CUDA 13.4+ vLLM image: headers/libs live in the toolkit, samples still under extras/CUPTI
[ -d "$CUPTI/include" ] || CUPTI_INC=$CUDA/include; [ -d "$CUPTI/include" ] && CUPTI_INC=$CUPTI/include
[ -d "$CUPTI/lib64" ] || CUPTI_LIB=$CUDA/lib64; [ -d "$CUPTI/lib64" ] && CUPTI_LIB=$CUPTI/lib64
SMS="75 80 86 87 89 90 100 103 110 120 121"
GEN=""; for sm in $SMS; do GEN="$GEN -gencode arch=compute_$sm,code=sm_$sm"; done
INC="-I$CUDA/include -I$CUPTI_INC -I$CUPTI/samples/common -I$HERE/src"
nvcc $GEN -lineinfo -cudart shared $INC -o "$OUT/vector_add_pm_sampling" \
  "$HERE/src/vector_add_pm_sampling.cu" -L$CUPTI_LIB -lcuda -L$CUDA/lib64 -lcupti
nvcc $GEN -lineinfo -cudart shared $INC -o "$OUT/vector_add_pm_sampling_onoff" \
  "$HERE/src/vector_add_pm_sampling_onoff.cu" -L$CUPTI_LIB -lcuda -L$CUDA/lib64 -lcupti
if [ -f "$HERE/src/vector_add_native.cu" ]; then
  nvcc $GEN -lineinfo -cudart shared -I$CUDA/include -o "$OUT/vector_add_native" "$HERE/src/vector_add_native.cu" -lcuda
fi
if [ -f "$HERE/scripts/nvml_logger.c" ]; then
  gcc -O2 -I$CUDA/include -o "$OUT/nvml_logger" "$HERE/scripts/nvml_logger.c" -L$CUDA/lib64/stubs -lnvidia-ml
fi
{
  echo "build"
  date
  nvcc --version | tail -2
  uftrace --version 2>&1 | head -3 || true
  ldd "$OUT/vector_add_pm_sampling" "$OUT/vector_add_pm_sampling_onoff" 2>/dev/null | grep -E "cudart|cupti|libcuda|:" || true
  ls -l "$OUT"
} | tee "$OUT/build_info.txt"
echo "build ok"
