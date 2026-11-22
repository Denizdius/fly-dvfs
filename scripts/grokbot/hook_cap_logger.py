"""grokbot des02 ratio logger + optional hook-gated static SM cap (sustrel method).
usage: python hook_cap_logger.py SOCK OUTDIR [FRAC]   (stop with SIGTERM)
- logs every snap_h2 scheduler-hook datagram (<dQIIIQII) to steps.csv (same columns as ratio_logger.py)
- NVML power / SM clock / util every 100 ms to nvml.csv (t = CLOCK_MONOTONIC, same base as tokenpowerbench energy.start_time)
- FRAC < 1: nothing is touched until the FIRST hook step (= generation start, never during model load / warm-up).
  Then the sustained SM clock is measured unlocked (median SM clock over samples with util >= 60 %, >= 5 s, >= 20 samples,
  give up after 120 s -> catalog max), and the SM clock is capped at FRAC x sustained, snapped to the nearest supported
  clock (nvmlDeviceSetGpuLockedClocks(0, target)), same as the sustrel arm. Clock lock is reset on exit.
- FRAC missing / >= 1 or SOCK '-' hook absent: observe only. Decisions -> cap.txt"""
import csv, os, signal, socket, struct, sys, threading, time
sock_path, out = sys.argv[1], sys.argv[2]
frac = float(sys.argv[3]) if len(sys.argv) > 3 else 1.0
MEASURE_S = 5.0
os.makedirs(out, exist_ok=True)
FMT = struct.Struct("<dQIIIQII")
stop = threading.Event(); first_step = threading.Event()
signal.signal(signal.SIGTERM, lambda *a: stop.set()); signal.signal(signal.SIGINT, lambda *a: stop.set())
busy = []  # (t, sm_mhz) with util >= 60
import pynvml as N
N.nvmlInit(); h = N.nvmlDeviceGetHandleByIndex(0)
capf = open(os.path.join(out, "cap.txt"), "w")
def note(s):
    capf.write(f"{time.monotonic():.4f} {s}\n"); capf.flush()

def nvml_loop():
    with open(os.path.join(out, "nvml.csv"), "w", newline="") as f:
        w = csv.writer(f); w.writerow(["t", "power_w", "sm_mhz", "mem_mhz", "util_gpu"])
        nxt = time.monotonic()
        while not stop.is_set():
            t = time.monotonic()
            try:
                p = N.nvmlDeviceGetPowerUsage(h) / 1000; sm = N.nvmlDeviceGetClockInfo(h, N.NVML_CLOCK_SM)
                mc = N.nvmlDeviceGetClockInfo(h, N.NVML_CLOCK_MEM); u = N.nvmlDeviceGetUtilizationRates(h).gpu
                w.writerow([f"{t:.4f}", f"{p:.2f}", sm, mc, u])
                if u >= 60: busy.append((t, sm))
            except Exception:
                pass
            nxt += 0.1; d = nxt - time.monotonic()
            if d > 0: time.sleep(d)
            else: nxt = time.monotonic()

def cap_loop():
    note(f"frac {frac} waiting for first hook step")
    while not stop.is_set() and not first_step.wait(0.05): pass
    if stop.is_set(): return
    t0 = time.monotonic(); note("first hook step -> measuring sustained clock unlocked")
    sustained = None
    while not stop.is_set():
        time.sleep(0.5); now = time.monotonic()
        if now - t0 < MEASURE_S: continue
        c = sorted(m for t, m in list(busy) if t >= t0)
        if len(c) >= 20: sustained = c[len(c) // 2]; break
        if now - t0 > 120: break
    if stop.is_set(): return
    clocks = sorted(N.nvmlDeviceGetSupportedGraphicsClocks(h, N.nvmlDeviceGetSupportedMemoryClocks(h)[0]))
    mx = N.nvmlDeviceGetMaxClockInfo(h, N.NVML_CLOCK_SM)
    if sustained is None: sustained = mx; note("no busy samples, using catalog max")
    tgt = min(clocks, key=lambda c: (abs(c - frac * sustained), c))
    N.nvmlDeviceSetGpuLockedClocks(h, 0, tgt)
    note(f"applied sustained={sustained} frac={frac} target={tgt} t_after_first_step={time.monotonic()-t0:.2f}")

th = threading.Thread(target=nvml_loop, daemon=True); th.start()
if frac < 1.0: tc = threading.Thread(target=cap_loop, daemon=True); tc.start()
if os.path.exists(sock_path): os.unlink(sock_path)
s = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
s.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 8 << 20); s.bind(sock_path); s.settimeout(0.5)
n = 0; last = 0
with open(os.path.join(out, "steps.csv"), "w", newline="") as f:
    w = csv.writer(f)
    w.writerow(["t", "seq", "total_tokens", "decode_tokens", "prefill_tokens", "prefill_ratio", "n_reqs", "ctx_sum", "waiting", "running"])
    while not stop.is_set():
        try: data = s.recv(64)
        except socket.timeout: continue
        except OSError: break
        if len(data) != FMT.size: continue
        t, seq, tot, dec, nreq, ctx, nw, nr = FMT.unpack(data)
        first_step.set()
        pre = tot - dec
        w.writerow([f"{t:.6f}", seq, tot, dec, pre, f"{pre / tot:.6f}" if tot else "", nreq, ctx, nw, nr])
        n += 1; last = seq
        if n % 500 == 0: f.flush()
stop.set(); th.join(timeout=2)
try: N.nvmlDeviceResetGpuLockedClocks(h); note("reset locked clocks")
except Exception as e: note(f"reset failed {e}")
os.unlink(sock_path)
with open(os.path.join(out, "logger_info.txt"), "w") as f:
    f.write(f"rows={n}\nlast_seq={last}\nmissing={last - n}\n")
