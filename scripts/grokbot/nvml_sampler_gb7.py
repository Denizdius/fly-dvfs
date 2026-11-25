"""GB-7: plain NVML power sampler for uncapped baselines. Writes OUT/nvml.csv with t (time.monotonic,
same clock as tokenpowerbench energy.start_time/end_time), power_w, sm_mhz every 100 ms until killed."""
import sys, time, signal, pynvml
pynvml.nvmlInit(); h = pynvml.nvmlDeviceGetHandleByIndex(0)
f = open(sys.argv[1] + "/nvml.csv", "w"); f.write("t,power_w,sm_mhz\n")
signal.signal(signal.SIGTERM, lambda *a: (f.close(), sys.exit(0)))
while True:
    f.write(f"{time.monotonic():.4f},{pynvml.nvmlDeviceGetPowerUsage(h)/1000:.2f},{pynvml.nvmlDeviceGetClockInfo(h, pynvml.NVML_CLOCK_SM)}\n"); f.flush()
    time.sleep(0.1)
