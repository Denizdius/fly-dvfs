# fake NVML (copied from the h5 replay mock): lock state in /tmp/fake_gpu.json; clock follows with 0.4 s latency; power lags 0.3 s
import json, time, os, random
F = "/tmp/fake_gpu.json"
NVML_CLOCK_SM, NVML_CLOCK_MEM = 0, 1
class NVMLError(Exception): pass
class NVMLError_NotFound(NVMLError): pass
SMAX = 2000
_st = dict(lock=None, t=time.monotonic(), frm=SMAX, E=0.0, last=time.monotonic(), p=300.0)
def _save():
    json.dump(dict(lock=_st["lock"], t=_st["t"], frm=_st["frm"]), open(F + ".tmp", "w")); os.replace(F + ".tmp", F)
def _clk():
    tgt = _st["lock"] or SMAX; dt = time.monotonic() - _st["t"]
    return tgt if dt >= 0.4 else _st["frm"] + (tgt - _st["frm"]) * dt / 0.4
def _upd():
    now = time.monotonic(); f = _clk() / SMAX
    ptrue = 80 + 320 * f ** 3
    a = min(1, (now - _st["last"]) / 0.3); _st["p"] += a * (ptrue - _st["p"])
    _st["E"] += ptrue * (now - _st["last"]); _st["last"] = now
def nvmlInit(): _save()
def nvmlShutdown(): pass
def nvmlDeviceGetHandleByIndex(i): return 0
def nvmlDeviceGetMaxClockInfo(h, c): return SMAX if c == 0 else 10000
def nvmlDeviceGetSupportedGraphicsClocks(h, m): return list(range(500, SMAX + 1, 15))
def nvmlDeviceGetClockInfo(h, c): _upd(); return int(_clk()) if c == 0 else 10000
def nvmlDeviceGetPowerUsage(h): _upd(); return int((_st["p"] + random.gauss(0, 3)) * 1000)
def nvmlDeviceGetTotalEnergyConsumption(h): _upd(); return int(_st["E"] * 1000)
def nvmlDeviceGetUtilizationRates(h):
    class U: gpu = 100
    return U()
def nvmlDeviceGetName(h): return "FakeGPU"
def nvmlDeviceGetEnforcedPowerLimit(h): return 400000
def nvmlDeviceSetGpuLockedClocks(h, a, b): _upd(); _st["frm"] = _clk(); _st["lock"] = b; _st["t"] = time.monotonic(); _save()
def nvmlDeviceResetGpuLockedClocks(h): _upd(); _st["frm"] = _clk(); _st["lock"] = None; _st["t"] = time.monotonic(); _save()
