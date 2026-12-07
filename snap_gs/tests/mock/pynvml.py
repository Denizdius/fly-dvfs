"""Mock pynvml for offline smoke tests (copied from the h7 mock). Lock state shared with the fake app via a file.
Synthetic GPU: max 3150 MHz, natural 2865; power ~ 40 + 150*(f/2865)^3 W when busy; EDP minimum near 0.75."""
import os, time, json
NVML_CLOCK_SM, NVML_CLOCK_MEM = 0, 1
class NVMLError(Exception): pass
ST = os.environ.get("MOCK_GPU_STATE", "/tmp/mock_gpu_state.json")
_E = [0.0]; _t = [time.monotonic()]
def _lock():
    try: return json.load(open(ST)).get("lock")
    except Exception: return None
def _pf():   # set only by fake_app_pfstart.py: prefill at the power limit runs at 1800 MHz (apl10-like)
    try: return json.load(open(ST)).get("pf", False)
    except Exception: return False
def _f():
    l = _lock(); nat = 1800 if _pf() else 2865
    return min(nat, l) if l else nat
def _busy():
    try: return json.load(open(ST)).get("busy", False)
    except Exception: return False
def nvmlInit(): pass
def nvmlShutdown(): pass
def nvmlDeviceGetHandleByIndex(i): return i
def nvmlDeviceGetName(h): return "MockGPU 4070Ti-like"
def nvmlDeviceGetMaxClockInfo(h, k): return 3150 if k == NVML_CLOCK_SM else 10501
def nvmlDeviceGetSupportedGraphicsClocks(h, m): return list(range(210, 3151, 15))
def nvmlDeviceGetClockInfo(h, k): return _f() if k == NVML_CLOCK_SM else 10501
def _scale():
    try: return float(json.load(open(ST)).get("power_scale", 1.0))
    except Exception: return 1.0
def _p(): return ((40 + 150 * (_f() / 2865) ** 3) if _busy() else 20) * _scale()
def nvmlDeviceGetPowerUsage(h):
    now = time.monotonic(); _E[0] += _p() * (now - _t[0]); _t[0] = now; return int(_p() * 1000)
def nvmlDeviceGetTotalEnergyConsumption(h):
    nvmlDeviceGetPowerUsage(h); return int(_E[0] * 1000)
class _U: gpu = 0
def nvmlDeviceGetUtilizationRates(h):
    u = _U(); u.gpu = 99 if _busy() else 0; return u
def nvmlDeviceGetEnforcedPowerLimit(h): return 285000
def nvmlDeviceSetGpuLockedClocks(h, a, b):
    d = {}
    try: d = json.load(open(ST))
    except Exception: pass
    d["lock"] = b; json.dump(d, open(ST, "w"))
def nvmlDeviceResetGpuLockedClocks(h):
    d = {}
    try: d = json.load(open(ST))
    except Exception: pass
    d["lock"] = None; json.dump(d, open(ST, "w"))
