"""NVML logger for the toggle test: one row every ~20 ms, CLOCK_MONOTONIC + realtime ns.
Stops when the stop file exists. No clock or power setting is ever made."""
import os, sys, time
import pynvml as N

out, stopf = sys.argv[1], sys.argv[2]
period = float(os.environ.get("NVML_PERIOD_S", "0.02"))
N.nvmlInit()
h = N.nvmlDeviceGetHandleByIndex(0)
FI_AVG, FI_INST = 185, 186  # NVML_FI_DEV_POWER_AVERAGE / NVML_FI_DEV_POWER_INSTANT

def fields():
    try:
        vals = N.nvmlDeviceGetFieldValues(h, [FI_AVG, FI_INST])
        res = []
        for v in vals:
            res.append(v.value.uiVal if v.nvmlReturn == 0 else "")
        return res
    except Exception:
        return ["", ""]

def safe(f, *a):
    try:
        return f(*a)
    except Exception:
        return ""

with open(out + ".meta", "w") as m:
    m.write(f"name={N.nvmlDeviceGetName(h)}\n")
    m.write(f"driver={N.nvmlSystemGetDriverVersion()}\n")
    m.write(f"power_limit_mw={safe(N.nvmlDeviceGetPowerManagementLimit, h)}\n")
    m.write(f"default_power_limit_mw={safe(N.nvmlDeviceGetPowerManagementDefaultLimit, h)}\n")
    m.write(f"fields_probe={fields()}\n")

f = open(out, "w", buffering=1 << 16)
f.write("mono_ns,real_ns,power_mw,power_avg_mw,power_inst_mw,energy_mj,sm_mhz,mem_mhz,util_gpu,util_mem,temp_c,fan_pct,pstate,clk_reasons\n")
nxt = time.monotonic()
n = 0
while not os.path.exists(stopf):
    mono = time.monotonic_ns(); real = time.time_ns()
    p = safe(N.nvmlDeviceGetPowerUsage, h)
    avg, inst = fields()
    e = safe(N.nvmlDeviceGetTotalEnergyConsumption, h)
    sm = safe(N.nvmlDeviceGetClockInfo, h, N.NVML_CLOCK_SM)
    mem = safe(N.nvmlDeviceGetClockInfo, h, N.NVML_CLOCK_MEM)
    u = safe(N.nvmlDeviceGetUtilizationRates, h)
    ug, um = (u.gpu, u.memory) if u != "" else ("", "")
    t = safe(N.nvmlDeviceGetTemperature, h, N.NVML_TEMPERATURE_GPU)
    fan = safe(N.nvmlDeviceGetFanSpeed, h)
    ps = safe(N.nvmlDeviceGetPerformanceState, h)
    cr = safe(N.nvmlDeviceGetCurrentClocksEventReasons, h) if hasattr(N, "nvmlDeviceGetCurrentClocksEventReasons") else safe(N.nvmlDeviceGetCurrentClocksThrottleReasons, h)
    f.write(f"{mono},{real},{p},{avg},{inst},{e},{sm},{mem},{ug},{um},{t},{fan},{ps},{cr}\n")
    n += 1
    if n % 250 == 0:
        f.flush()
    nxt += period
    d = nxt - time.monotonic()
    if d > 0:
        time.sleep(d)
    else:
        nxt = time.monotonic()
f.close()
N.nvmlShutdown()
