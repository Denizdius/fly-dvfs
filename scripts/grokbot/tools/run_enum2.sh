#!/bin/bash
set -u; OUT=$1
CU=$(ls -d /usr/local/cuda*/targets/x86_64-linux | head -1)
g++ -O1 -std=c++17 -I$CU/include $(dirname $0)/cupti_pm_enum.cc -o /tmp/e -L$CU/lib -lcupti -lcuda || exit 1
CH=$(nvidia-smi --query-gpu=name --format=csv,noheader | tr ' ' _)
/tmp/e /tmp/x sm__cycles_active.sum+sm__cycles_elapsed.sum+dram__bytes.sum sm__cycles_active.avg+sm__cycles_elapsed.avg+gr__cycles_active.sum+gr__cycles_elapsed.max+gpc__cycles_elapsed.avg.per_second+dram__bytes.sum+dram__throughput.avg.pct_of_peak_sustained_elapsed dramc__read_throughput.avg.pct_of_peak_sustained_elapsed dramc__write_throughput.avg.pct_of_peak_sustained_elapsed > $OUT/${CH}_sets.txt 2>&1; cat $OUT/${CH}_sets.txt
