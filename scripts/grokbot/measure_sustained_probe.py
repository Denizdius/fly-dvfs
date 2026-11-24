"""Uncapped busy probe of the sustained SM clock (same definition as hook_cap_logger.py).

Median SM clock over NVML samples with util >= 60 %, over >= 5 s, needing
>= 20 busy samples. The workload is an unlocked PyTorch matmul, run at
campaign start BEFORE any generation, so every later cap can use a reference
known in advance (pct x this clock).

usage: python measure_sustained_probe.py OUT.json [DURATION_S]
"""
import json, os, sys, threading, time

out = sys.argv[1]
dur = float(sys.argv[2]) if len(sys.argv) > 2 else 7.0
os.makedirs(os.path.dirname(out) or ".", exist_ok=True)

import torch
import pynvml as N

N.nvmlInit()
h = N.nvmlDeviceGetHandleByIndex(0)
mx = int(N.nvmlDeviceGetMaxClockInfo(h, N.NVML_CLOCK_SM))
name = N.nvmlDeviceGetName(h)
if isinstance(name, bytes):
    name = name.decode()

samples = []  # (t, sm, util, power_w)
stop = threading.Event()

def nvml_loop():
    nxt = time.monotonic()
    while not stop.is_set():
        t = time.monotonic()
        try:
            sm = N.nvmlDeviceGetClockInfo(h, N.NVML_CLOCK_SM)
            u = N.nvmlDeviceGetUtilizationRates(h).gpu
            p = N.nvmlDeviceGetPowerUsage(h) / 1000.0
            samples.append((t, int(sm), int(u), float(p)))
        except Exception:
            pass
        nxt += 0.1
        d = nxt - time.monotonic()
        if d > 0:
            time.sleep(d)
        else:
            nxt = time.monotonic()

th = threading.Thread(target=nvml_loop, daemon=True)
th.start()
t_busy0 = time.monotonic()
# large fp16 GEMM keeps SMs busy without needing a model load
a = torch.randn(8192, 8192, device="cuda", dtype=torch.float16)
b = torch.randn(8192, 8192, device="cuda", dtype=torch.float16)
while time.monotonic() - t_busy0 < dur:
    a = a @ b
torch.cuda.synchronize()
t_busy1 = time.monotonic()
stop.set()
th.join(timeout=1.5)

# ignore a short ramp at the start of the kernel
busy = [sm for t, sm, u, _p in samples if u >= 60 and t >= t_busy0 + 0.5]
busy_all = [sm for t, sm, u, _p in samples if u >= 60]
src = busy if len(busy) >= 20 else busy_all
method = "median_sm_util_ge60"
if len(src) >= 20:
    s = sorted(src)
    sustained = int(s[len(s) // 2])
else:
    sustained = mx
    method = "catalog_max_fallback"
    if src:
        s = sorted(src)
        sustained = int(s[len(s) // 2])
        method = "median_sm_util_ge60_short"

rec = {
    "gpu_name": name,
    "sustained_mhz": sustained,
    "sm_max": mx,
    "method": method,
    "n_busy": len(src),
    "n_samples": len(samples),
    "probe_s": round(t_busy1 - t_busy0, 3),
    "util_threshold": 60,
    "min_busy": (min(src) if src else None),
    "max_busy": (max(src) if src else None),
    "mean_busy": (round(sum(src) / len(src), 1) if src else None),
    "pmax_w": (max(p for _t, _sm, _u, p in samples) if samples else None),
}
with open(out, "w") as f:
    json.dump(rec, f, indent=2)
    f.write("\n")
print(json.dumps(rec, indent=2))
if rec["sustained_mhz"] <= 0:
    sys.exit(2)
