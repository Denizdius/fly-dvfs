#!/bin/bash
# Runs INSIDE the CUDA 13.2.1 devel container. Builds both arms with the flags of NVIDIA's pm_sampling Makefile
# (same SMS gencode list, -lineinfo, same include and link paths; native arm without CUPTI) plus the NVML logger.
# usage: bash scripts/build.sh OUT_BIN_DIR
set -euo pipefail
HERE="$(cd "$(dirname "$0")/.." && pwd)"; OUT="${1:?bin dir}"; mkdir -p "$OUT"
CUDA=/usr/local/cuda; CUPTI=$CUDA/extras/CUPTI
SMS="75 80 86 87 89 90 100 103 110 120 121"   # = SMS in samples/pm_sampling/Makefile (CUPTI 13.2.1)
GEN=""; for sm in $SMS; do GEN="$GEN -gencode arch=compute_$sm,code=sm_$sm"; done
INC="-I$CUDA/include -I$CUPTI/include -I$CUPTI/samples/common -I$HERE/src"
nvcc $GEN -lineinfo $INC -o "$OUT/vector_add_pm_sampling" "$HERE/src/vector_add_pm_sampling.cu" -L$CUPTI/lib64 -lcuda -L$CUDA/lib64 -lcupti
nvcc $GEN -lineinfo -I$CUDA/include -o "$OUT/vector_add_native" "$HERE/src/vector_add_native.cu" -lcuda
gcc -O2 -I$CUDA/include -o "$OUT/nvml_logger" "$HERE/scripts/nvml_logger.c" -L$CUDA/lib64/stubs -lnvidia-ml
nvcc --version | tail -2 > "$OUT/build_info.txt"; ls -l "$OUT" >> "$OUT/build_info.txt"
echo "build ok"
