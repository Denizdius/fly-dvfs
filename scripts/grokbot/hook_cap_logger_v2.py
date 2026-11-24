"""grokbot hook-gated static SM cap v2.

usage: python hook_cap_logger_v2.py SOCK OUTDIR [FRAC] [SUSTAINED_MHZ]   (stop with SIGTERM)

- logs every snap_h2 scheduler-hook datagram (<dQIIIQII) to steps.csv
- NVML power / SM clock / util every 100 ms to nvml.csv (t = CLOCK_MONOTONIC,
  same base as tokenpowerbench energy.start_time)
- FRAC < 1: at the FIRST hook step (= generation start, never during model load
  / warm-up) immediately issue nvmlDeviceSetGpuLockedClocks(0, snap(FRAC x
  SUSTAINED_MHZ)). The reference clock must be known BEFORE generation
  (campaign-start busy probe passed as argv[4] or FLYDVFS_SUSTAINED_MHZ).
  It is never measured during the run. A 5 s post-cap SM median is logged
  only; it does not change the cap.
- Clock lock is reset on exit. FRAC missing / >= 1 or SOCK '-' : observe only.
  Decisions -> cap.txt
"""
import csv, os, signal, socket, struct, sys, threading, time

sock_path, out = sys.argv[1], sys.argv[2]
frac = float(sys.argv[3]) if len(sys.argv) > 3 else 1.0
if len(sys.argv) > 4 and sys.argv[4] not in ("", "-"):
    sustained = int(float(sys.argv[4]))
else:
    sustained = int(float(os.environ.get("FLYDVFS_SUSTAINED_MHZ", "0") or 0))

if frac < 1.0 and sustained <= 0:
    sys.exit("hook_cap_logger_v2: FRAC<1 requires a pre-generation reference clock "
             "(argv[4] or FLYDVFS_SUSTAINED_MHZ)")

os.makedirs(out, exist_ok=True)
FMT = struct.Struct("<dQIIIQII")
stop = threading.Event()
first_step = threading.Event()
signal.signal(signal.SIGTERM, lambda *a: stop.set())
signal.signal(signal.SIGINT, lambda *a: stop.set())
busy = []  # (t, sm_mhz) with util >= 60
import pynvml as N
N.nvmlInit()
h = N.nvmlDeviceGetHandleByIndex(0)
capf = open(os.path.join(out, "cap.txt"), "w")

def note(s):
    capf.write(f"{time.monotonic():.4f} {s}\n")
    capf.flush()

def nvml_loop():
    with open(os.path.join(out, "nvml.csv"), "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["t", "power_w", "sm_mhz", "mem_mhz", "util_gpu"])
        nxt = time.monotonic()
        while not stop.is_set():
            t = time.monotonic()
            try:
                p = N.nvmlDeviceGetPowerUsage(h) / 1000
                sm = N.nvmlDeviceGetClockInfo(h, N.NVML_CLOCK_SM)
                mc = N.nvmlDeviceGetClockInfo(h, N.NVML_CLOCK_MEM)
                u = N.nvmlDeviceGetUtilizationRates(h).gpu
                w.writerow([f"{t:.4f}", f"{p:.2f}", sm, mc, u])
                if u >= 60:
                    busy.append((t, sm))
            except Exception:
                pass
            nxt += 0.1
            d = nxt - time.monotonic()
            if d > 0:
                time.sleep(d)
            else:
                nxt = time.monotonic()

def cap_loop():
    note(f"frac {frac} ref={sustained} waiting for first hook step")
    while not stop.is_set() and not first_step.wait(0.05):
        pass
    if stop.is_set():
        return
    t0 = time.monotonic()
    note("first hook step -> issuing lock immediately")
    clocks = sorted(N.nvmlDeviceGetSupportedGraphicsClocks(
        h, N.nvmlDeviceGetSupportedMemoryClocks(h)[0]))
    tgt = min(clocks, key=lambda c: (abs(c - frac * sustained), c))
    N.nvmlDeviceSetGpuLockedClocks(h, 0, tgt)
    t_issued = time.monotonic()
    note(f"issued sustained={sustained} frac={frac} target={tgt} t_after_first_step={t_issued - t0:.4f}")
    reached = None
    deadline = t_issued + 2.0
    while time.monotonic() < deadline and not stop.is_set():
        try:
            sm = int(N.nvmlDeviceGetClockInfo(h, N.NVML_CLOCK_SM))
        except Exception:
            sm = None
        if sm is not None and sm == tgt:
            reached = sm
            break
        time.sleep(0.01)
    if reached is not None:
        note(f"sm reached target={tgt} sm={reached} t_after_issue={time.monotonic() - t_issued:.4f}")
    else:
        try:
            sm = int(N.nvmlDeviceGetClockInfo(h, N.NVML_CLOCK_SM))
        except Exception:
            sm = -1
        note(f"sm not confirmed at target={tgt} last_sm={sm} t_after_issue={time.monotonic() - t_issued:.4f}")
    # 5 s post-cap observation, log only; does not change the cap
    t_log0 = time.monotonic()
    while not stop.is_set() and time.monotonic() - t_log0 < 5.0:
        time.sleep(0.25)
    post = [m for t, m in list(busy) if t >= t_issued]
    if post:
        s = sorted(post)
        note(f"postcap_5s_median_sm={s[len(s) // 2]} n={len(s)} (log only, cap unchanged)")
    else:
        note("postcap_5s no busy samples (log only, cap unchanged)")

th = threading.Thread(target=nvml_loop, daemon=True)
th.start()
if frac < 1.0:
    tc = threading.Thread(target=cap_loop, daemon=True)
    tc.start()
if os.path.exists(sock_path):
    os.unlink(sock_path)
s = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
s.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 8 << 20)
s.bind(sock_path)
s.settimeout(0.5)
n = 0
last = 0
with open(os.path.join(out, "steps.csv"), "w", newline="") as f:
    w = csv.writer(f)
    w.writerow(["t", "seq", "total_tokens", "decode_tokens", "prefill_tokens",
                "prefill_ratio", "n_reqs", "ctx_sum", "waiting", "running"])
    while not stop.is_set():
        try:
            data = s.recv(64)
        except socket.timeout:
            continue
        except OSError:
            break
        if len(data) != FMT.size:
            continue
        t, seq, tot, dec, nreq, ctx, nw, nr = FMT.unpack(data)
        first_step.set()
        pre = tot - dec
        w.writerow([f"{t:.6f}", seq, tot, dec, pre,
                    f"{pre / tot:.6f}" if tot else "", nreq, ctx, nw, nr])
        n += 1
        last = seq
        if n % 500 == 0:
            f.flush()
stop.set()
th.join(timeout=2)
try:
    N.nvmlDeviceResetGpuLockedClocks(h)
    note("reset locked clocks")
except Exception as e:
    note(f"reset failed {e}")
try:
    os.unlink(sock_path)
except OSError:
    pass
with open(os.path.join(out, "logger_info.txt"), "w") as f:
    f.write(f"rows={n}\nlast_seq={last}\nmissing={last - n}\n")
