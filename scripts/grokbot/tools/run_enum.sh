#!/bin/bash
# run inside the benchmark container with GPU: bash run_enum.sh OUTDIR
set -u; OUT=$1; mkdir -p $OUT
CU=$(ls -d /usr/local/cuda*/targets/x86_64-linux | head -1)
g++ -O1 -std=c++17 -I$CU/include $(dirname $0)/cupti_pm_enum.cc -o /tmp/cupti_pm_enum -L$CU/lib -L/usr/local/cuda/lib64 -lcupti -lcuda || exit 1
CH=$(nvidia-smi --query-gpu=name --format=csv,noheader | tr ' ' _)
/tmp/cupti_pm_enum $OUT/$CH \
 sm__cycles_active.sum sm__cycles_active.avg sm__cycles_active.max sm__cycles_elapsed.sum sm__cycles_elapsed.avg sm__cycles_elapsed.max \
 gpc__cycles_elapsed.max gpc__cycles_elapsed.avg.per_second sys__cycles_elapsed.avg.per_second gr__cycles_active.sum gr__cycles_active.avg gr__cycles_elapsed.max \
 sm__cycles_active.avg.pct_of_peak_sustained_elapsed gr__cycles_active.sum.pct_of_peak_sustained_elapsed smsp__cycles_active.avg tpc__cycles_active.avg \
 sm__throughput.avg.pct_of_peak_sustained_elapsed sm__inst_executed_realtime.avg.per_cycle_active sm__pipe_tensor_cycles_active_realtime.avg.pct_of_peak_sustained_elapsed \
 dram__bytes.sum dram__bytes.sum.per_second dram__bytes_read.sum dram__bytes_write.sum dram__read_throughput.avg.pct_of_peak_sustained_elapsed \
 dram__write_throughput.avg.pct_of_peak_sustained_elapsed dram__throughput.avg.pct_of_peak_sustained_elapsed dram__cycles_elapsed.avg.per_second \
 fbpa__dram_read_bytes.sum gpu__time_duration.sum > $OUT/${CH}_candidates.txt 2>&1
cat $OUT/${CH}_candidates.txt
