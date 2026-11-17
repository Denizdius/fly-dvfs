#!/usr/bin/env python3
"""grokbot: NVML GPM poller (no CUPTI). usage: gpm_poll.py OUT.csv [interval_ms=100] [gpu=0]
Writes t_unix, sm_util, sm_occ, dram_bw_util, gr_util, any_tensor per interval. Prints support info first."""
import sys, time, signal
import pynvml as N
out = sys.argv[1]; iv = float(sys.argv[2]) / 1000 if len(sys.argv) > 2 else 0.1
gi = int(sys.argv[3]) if len(sys.argv) > 3 else 0
N.nvmlInit(); h = N.nvmlDeviceGetHandleByIndex(gi)
sup = N.nvmlGpmQueryDeviceSupport(h).isSupportedDevice
print(f"[gpm] device={N.nvmlDeviceGetName(h)} driver={N.nvmlSystemGetDriverVersion()} gpm_supported={sup}", flush=True)
if not sup:
    sys.exit(3)
M = [("sm_util", N.NVML_GPM_METRIC_SM_UTIL), ("sm_occ", N.NVML_GPM_METRIC_SM_OCCUPANCY),
     ("dram_bw_util", N.NVML_GPM_METRIC_DRAM_BW_UTIL), ("gr_util", N.NVML_GPM_METRIC_GRAPHICS_UTIL),
     ("any_tensor", N.NVML_GPM_METRIC_ANY_TENSOR_UTIL)]
stop = False
def _s(*a):
    global stop; stop = True
signal.signal(signal.SIGTERM, _s); signal.signal(signal.SIGINT, _s)
a, b = N.nvmlGpmSampleAlloc(), N.nvmlGpmSampleAlloc()
N.nvmlGpmSampleGet(h, a)
f = open(out, "w"); f.write("t," + ",".join(n for n, _ in M) + "\n")
n_ok = n_err = 0; t_next = time.time() + iv
while not stop:
    time.sleep(max(0.0, t_next - time.time())); t_next += iv
    N.nvmlGpmSampleGet(h, b)
    g = N.c_nvmlGpmMetricsGet_t(); g.version = N.NVML_GPM_METRICS_GET_VERSION
    g.numMetrics = len(M); g.sample1 = a; g.sample2 = b
    for i, (_, mid) in enumerate(M): g.metrics[i].metricId = mid
    try:
        N.nvmlGpmMetricsGet(g)
        vals = [g.metrics[i].value if g.metrics[i].nvmlReturn == 0 else float("nan") for i in range(len(M))]
        n_ok += 1
    except N.NVMLError as e:
        vals = [float("nan")] * len(M); n_err += 1
    f.write(f"{time.time():.3f}," + ",".join(f"{v:.2f}" for v in vals) + "\n")
    a, b = b, a
f.close(); print(f"[gpm] stop ok={n_ok} err={n_err}", flush=True)
