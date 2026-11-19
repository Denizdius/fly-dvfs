"""Log NVML total-energy counter + power.draw every 100 ms with time.monotonic() (same clock as tokenpowerbench start/end_time).
usage: energy_logger.py OUT.csv STOPFILE"""
import os, sys, time, pynvml
out, stop = sys.argv[1], sys.argv[2]
pynvml.nvmlInit(); h = pynvml.nvmlDeviceGetHandleByIndex(0)
with open(out, "w") as f:
    f.write("mono_s,energy_mj,power_mw,sm_mhz,mem_mhz\n")
    while not os.path.exists(stop):
        t = time.monotonic()
        try:
            e = pynvml.nvmlDeviceGetTotalEnergyConsumption(h); p = pynvml.nvmlDeviceGetPowerUsage(h)
            sm = pynvml.nvmlDeviceGetClockInfo(h, pynvml.NVML_CLOCK_SM); mem = pynvml.nvmlDeviceGetClockInfo(h, pynvml.NVML_CLOCK_MEM)
            f.write(f"{t:.4f},{e},{p},{sm},{mem}\n"); f.flush()
        except pynvml.NVMLError as ex:
            f.write(f"{t:.4f},err,{ex},,\n")
        time.sleep(0.1)
