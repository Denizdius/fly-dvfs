"""grokbot ratio logger (observe only): receives every snap_h2 scheduler-hook datagram (<dQIIIQII, 48 bytes) on a UNIX
socket and writes one CSV row per step; a thread logs NVML power / SM clock every 100 ms. Never sets clocks or limits.
usage: python ratio_logger.py SOCK OUTDIR   (stop with SIGTERM)"""
import csv, os, signal, socket, struct, sys, threading, time
sock_path, out = sys.argv[1], sys.argv[2]
os.makedirs(out, exist_ok=True)
FMT = struct.Struct("<dQIIIQII")
stop = threading.Event()
signal.signal(signal.SIGTERM, lambda *a: stop.set()); signal.signal(signal.SIGINT, lambda *a: stop.set())

def nvml_loop():
    try:
        import pynvml as N
        N.nvmlInit(); h = N.nvmlDeviceGetHandleByIndex(0)
    except Exception as e:
        print("nvml disabled:", e, flush=True); return
    with open(os.path.join(out, "nvml.csv"), "w", newline="") as f:
        w = csv.writer(f); w.writerow(["t", "power_w", "sm_mhz", "mem_mhz", "util_gpu"])
        nxt = time.monotonic()
        while not stop.is_set():
            t = time.monotonic()
            try:
                p = N.nvmlDeviceGetPowerUsage(h) / 1000; sm = N.nvmlDeviceGetClockInfo(h, N.NVML_CLOCK_SM)
                mc = N.nvmlDeviceGetClockInfo(h, N.NVML_CLOCK_MEM); u = N.nvmlDeviceGetUtilizationRates(h).gpu
                w.writerow([f"{t:.4f}", f"{p:.2f}", sm, mc, u])
            except Exception:
                pass
            nxt += 0.1; d = nxt - time.monotonic()
            if d > 0: time.sleep(d)
            else: nxt = time.monotonic()

th = threading.Thread(target=nvml_loop, daemon=True); th.start()
if os.path.exists(sock_path): os.unlink(sock_path)
s = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
s.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 8 << 20); s.bind(sock_path); s.settimeout(0.5)
n = 0; last = 0
with open(os.path.join(out, "steps.csv"), "w", newline="") as f:
    w = csv.writer(f)
    w.writerow(["t", "seq", "total_tokens", "decode_tokens", "prefill_tokens", "prefill_ratio", "n_reqs", "ctx_sum", "waiting", "running"])
    while not stop.is_set():
        try:
            data = s.recv(64)
        except socket.timeout:
            continue
        except OSError:
            break
        if len(data) != FMT.size: continue
        t, seq, tot, dec, nreq, ctx, nw, nr = FMT.unpack(data)
        pre = tot - dec
        w.writerow([f"{t:.6f}", seq, tot, dec, pre, f"{pre / tot:.6f}" if tot else "", nreq, ctx, nw, nr])
        n += 1; last = seq
        if n % 500 == 0: f.flush()
stop.set(); th.join(timeout=2); os.unlink(sock_path)
with open(os.path.join(out, "logger_info.txt"), "w") as f:
    f.write(f"rows={n}\nlast_seq={last}\nmissing={last - n}\n")
