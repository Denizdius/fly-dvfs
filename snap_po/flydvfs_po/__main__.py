"""grokbot phase oracle: fixed per-shape PREFILL cap and DECODE cap, switched at the phase boundary. No search.

usage: python -m flydvfs_po --out DIR --pf-pct 75 --dec-pct 70 [--gpu 0] [--max-mhz 3150] -- application args...

- Caps are % of the MAX SM clock (--max-mhz, default = NVML max clock), snapped to the nearest supported clock
  (same snap as the static runs: 75% of 3150 -> 2355 MHz).
- Starts unlocked (100%). Nothing is capped until the first vLLM scheduler step arrives from the hook
  (model load / warm-up stay uncapped).
- Phase detection = h5's: a scheduler step is prefill when (total - decode)/total > 0.1 (FLYDVFS_PO_RATIO).
  A prefill wave starts at the first prefill step; it ends when no prefill step arrived for 0.3 s (FLYDVFS_PO_GAP).
  During a wave the clock is locked at the prefill cap, otherwise at the decode cap.
  Optional FLYDVFS_PO_MIN_WAVE (s, default 0): switch to the prefill cap only after the wave has lasted that long.
- If pf == dec the run is a plain static run (one lock at the first step).
Logs: steps.csv (+ level column = MHz locked), nvml.csv (100 ms, incl. energy counter), po_switches.csv, po_summary.json.
Clocks are reset at the end, on error, and on SIGTERM.
"""
from __future__ import annotations
import argparse, bisect, csv, json, os, signal, socket, struct, subprocess, sys, tempfile, threading, time
from pathlib import Path
import pynvml as N

E = os.environ.get
RATIO = float(E("FLYDVFS_PO_RATIO", "0.1"))
GAP = float(E("FLYDVFS_PO_GAP", "0.3"))
MIN_WAVE = float(E("FLYDVFS_PO_MIN_WAVE", "0"))
TICK = float(E("FLYDVFS_PO_TICK", "0.01"))
FMT = struct.Struct("<dQIIIQII")
HOOK_DIR = str(Path(__file__).resolve().parent / "hook")


class Hook:
    """Receives scheduler-step datagrams (same format as h5) and keeps every step."""
    def __init__(self, path, out, lock_at):
        self.path = path
        self.s = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
        self.s.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 8 << 20)
        self.s.bind(path)
        self.s.settimeout(0.2)
        self.f = open(out / "steps.csv", "w", newline="")
        self.w = csv.writer(self.f)
        self.w.writerow(["t", "seq", "total_tokens", "decode_tokens", "prefill_tokens", "prefill_ratio", "n_reqs", "ctx_sum", "waiting", "running", "level"])
        self.lock = threading.Lock(); self.steps = []; self.n = 0; self.last_seq = 0; self.first_t = None
        self.lock_at = lock_at; self.stop = threading.Event()
        self.th = threading.Thread(target=self.run, daemon=True); self.th.start()

    def run(self):
        while not self.stop.is_set():
            try:
                d = self.s.recv(64)
            except socket.timeout:
                continue
            except OSError:
                return
            if len(d) != FMT.size:
                continue
            t, seq, tot, dec, nreq, ctx, nw, nr = FMT.unpack(d)
            pre = tot - dec
            self.w.writerow([f"{t:.6f}", seq, tot, dec, pre, f"{(pre / tot if tot else 0):.6f}", nreq, ctx, nw, nr, self.lock_at(t) or ""])
            with self.lock:
                if self.first_t is None:
                    self.first_t = t
                self.n += 1; self.last_seq = seq
                self.steps.append((t, seq, tot, dec, nreq, ctx, nw, nr))
            if self.n % 500 == 0:
                self.f.flush()

    def close(self):
        self.stop.set(); self.th.join(timeout=2); self.f.close(); self.s.close()
        try:
            os.unlink(self.path)
        except OSError:
            pass


class Gpu:
    def __init__(self, idx, out):
        N.nvmlInit()
        self.h = N.nvmlDeviceGetHandleByIndex(idx)
        self.lock = threading.Lock()
        mem_max = N.nvmlDeviceGetMaxClockInfo(self.h, N.NVML_CLOCK_MEM)
        try:
            self.supported = sorted(set(N.nvmlDeviceGetSupportedGraphicsClocks(self.h, mem_max)))
        except N.NVMLError:
            self.supported = []
        self.sm_max = N.nvmlDeviceGetMaxClockInfo(self.h, N.NVML_CLOCK_SM)
        self.locked = None
        self.rows = []          # (t, power_w, sm_mhz, util, energy_j)
        self.stop = threading.Event()
        self.f = open(out / "nvml.csv", "w", newline="")
        self.w = csv.writer(self.f)
        self.w.writerow(["t", "power_w", "energy_mj", "sm_mhz", "mem_mhz", "util_gpu", "lock_mhz"])
        self.th = threading.Thread(target=self.run, daemon=True); self.th.start()

    def snap(self, mhz):
        if not self.supported:
            return int(round(mhz))
        i = bisect.bisect_left(self.supported, mhz)
        cands = [self.supported[j] for j in (i - 1, i) if 0 <= j < len(self.supported)]
        return min(cands, key=lambda c: (abs(c - mhz), c))

    def run(self):
        nxt = time.monotonic()
        while not self.stop.is_set():
            t = time.monotonic()
            try:
                with self.lock:
                    p = N.nvmlDeviceGetPowerUsage(self.h) / 1000
                    e = N.nvmlDeviceGetTotalEnergyConsumption(self.h)
                    sm = N.nvmlDeviceGetClockInfo(self.h, N.NVML_CLOCK_SM)
                    mc = N.nvmlDeviceGetClockInfo(self.h, N.NVML_CLOCK_MEM)
                    u = N.nvmlDeviceGetUtilizationRates(self.h).gpu
                    self.rows.append((t, p, sm, u, e / 1000.0))
                self.w.writerow([f"{t:.4f}", f"{p:.2f}", e, sm, mc, u, self.locked or ""])
            except N.NVMLError:
                pass
            nxt += 0.1
            d = nxt - time.monotonic()
            if d > 0:
                time.sleep(d)
            else:
                nxt = time.monotonic()

    def energy_at(self, t):
        with self.lock:
            rows = self.rows; n = len(rows)
            if n == 0:
                return None
            i = bisect.bisect_left(rows, (t,))
            if i <= 0:
                return rows[0][4]
            if i >= n:
                return rows[-1][4]
            a, b = rows[i - 1], rows[i]
        if b[0] <= a[0]:
            return b[4]
        return a[4] + (b[4] - a[4]) * (t - a[0]) / (b[0] - a[0])

    def set_lock(self, mhz):
        with self.lock:
            N.nvmlDeviceSetGpuLockedClocks(self.h, 0, mhz)
        self.locked = mhz

    def reset(self):
        try:
            with self.lock:
                N.nvmlDeviceResetGpuLockedClocks(self.h)
        except N.NVMLError:
            pass
        self.locked = None

    def close(self):
        self.stop.set(); self.th.join(timeout=2); self.f.close()


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--gpu", type=int, default=0)
    ap.add_argument("--pf-pct", type=float, required=True, help="prefill cap, %% of max SM clock")
    ap.add_argument("--dec-pct", type=float, required=True, help="decode cap, %% of max SM clock")
    ap.add_argument("--max-mhz", type=float, default=None, help="reference max clock (default: NVML max)")
    ap.add_argument("command", nargs=argparse.REMAINDER)
    a = ap.parse_args(argv)
    cmd = [c for c in a.command if c != "--"]
    out = a.out; out.mkdir(parents=True, exist_ok=True)
    tmp = tempfile.mkdtemp(prefix="po-"); sock = os.path.join(tmp, "hook.sock")
    gpu = Gpu(a.gpu, out); gpu.reset()
    ref = a.max_mhz or gpu.sm_max
    MHZ = {"prefill": gpu.snap(a.pf_pct / 100 * ref), "decode": gpu.snap(a.dec_pct / 100 * ref)}
    hist = [(0.0, None)]      # (t, locked MHz or None)

    def lock_at(t):
        for i in range(len(hist) - 1, -1, -1):
            if hist[i][0] <= t:
                return hist[i][1]
        return None

    hook = Hook(sock, out, lock_at)
    sw = open(out / "po_switches.csv", "w", newline="")
    sww = csv.writer(sw); sww.writerow(["t", "t_rel", "phase", "lock_mhz", "reason"])
    t0 = time.monotonic()
    cur = {"phase": None, "n": 0}

    def apply(phase, why, t):
        if cur["phase"] == phase:
            return
        gpu.set_lock(MHZ[phase])
        hist.append((time.monotonic(), MHZ[phase]))
        if cur["phase"] is not None:
            cur["n"] += 1
        cur["phase"] = phase
        sww.writerow([f"{t:.6f}", f"{t - t0:.3f}", phase, MHZ[phase], why])

    stop = {"sig": False}
    signal.signal(signal.SIGTERM, lambda *_: stop.__setitem__("sig", True))
    env = os.environ.copy()
    env["FLYDVFS_HOOK_SOCK"] = sock
    env["PYTHONPATH"] = HOOK_DIR + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    summary = dict(controller="phase_oracle", pf_pct=a.pf_pct, dec_pct=a.dec_pct, ref_mhz=ref, pf_mhz=MHZ["prefill"],
                   dec_mhz=MHZ["decode"], ratio_thr=RATIO, wave_gap_s=GAP, min_wave_s=MIN_WAVE,
                   gpu=N.nvmlDeviceGetName(gpu.h), sm_max=gpu.sm_max,
                   power_limit_w=N.nvmlDeviceGetEnforcedPowerLimit(gpu.h) / 1000, command=cmd)
    proc = None; rc = 1
    phase_t = {"prefill": 0.0, "decode": 0.0}; lock_t = {}; waves = []
    try:
        proc = subprocess.Popen(cmd, env=env)
        while proc.poll() is None and hook.first_t is None and not stop["sig"]:
            time.sleep(0.02)
        summary["first_step_after_launch_s"] = round(time.monotonic() - t0, 2)
        idx = 0; wave_on = False; wave_t0 = 0.0; last_pf_t = -1e9; prev = None
        while proc.poll() is None and not stop["sig"]:
            with hook.lock:
                new = hook.steps[idx:]
            idx += len(new)
            for s in new:
                t, seq, tot, dec = s[0], s[1], s[2], s[3]
                is_pf = tot > 0 and (tot - dec) / tot > RATIO
                if prev is not None and 0 < t - prev[0] < 2.0:
                    dt = t - prev[0]
                    phase_t["prefill" if prev[1] else "decode"] += dt
                    lk = lock_at(prev[0]); lock_t[lk] = lock_t.get(lk, 0.0) + dt
                prev = (t, is_pf)
                if is_pf:
                    if not wave_on:
                        wave_on = True; wave_t0 = t
                    last_pf_t = t
                    if t - wave_t0 >= MIN_WAVE:
                        apply("prefill", "prefill step", t)
                    elif cur["phase"] is None:
                        apply("decode", "first step (wave shorter than min_wave)", t)
                elif cur["phase"] is None:
                    apply("decode", "first step", t)
            now = time.monotonic()
            if wave_on and now - last_pf_t >= GAP:
                wave_on = False; waves.append(round(last_pf_t - wave_t0, 3))
                apply("decode", f"no prefill step for {GAP}s", now)
            elif cur["phase"] is None and hook.first_t is not None and not wave_on:
                apply("decode", "first step", now)
            time.sleep(TICK)
        rc = proc.wait() if proc.poll() is not None or not stop["sig"] else 143
    finally:
        gpu.reset()
        hist.append((time.monotonic(), None))
        sww.writerow([f"{time.monotonic():.6f}", f"{time.monotonic() - t0:.3f}", "end", "", "reset clocks (unlocked)"])
        if proc is not None and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=20)
            except subprocess.TimeoutExpired:
                proc.kill(); proc.wait()
        if proc is not None and proc.returncode is not None:
            rc = proc.returncode
        hook.close(); time.sleep(0.2); gpu.close(); sw.close()
        with hook.lock:
            steps = list(hook.steps)
        gen = {}
        if len(steps) >= 2:
            ta, tb = steps[0][0], steps[-1][0]
            ea, eb = gpu.energy_at(ta), gpu.energy_at(tb)
            gen = dict(gen_window_s=round(tb - ta, 2), gen_window_energy_j=round(eb - ea, 1) if ea is not None and eb is not None else None)
        summary.update(rc=rc, switches=cur["n"], hook_msgs=hook.n, hook_missing=hook.last_seq - hook.n,
                       phase_time_s={k: round(v, 2) for k, v in phase_t.items()},
                       lock_time_s={str(k): round(v, 2) for k, v in lock_t.items()},
                       n_waves=len(waves), median_wave_s=sorted(waves)[len(waves) // 2] if waves else None,
                       wall_s=round(time.monotonic() - t0, 2), **gen)
        (out / "po_summary.json").write_text(json.dumps(summary, indent=1, default=str))
        try:
            N.nvmlShutdown()
        except N.NVMLError:
            pass
        try:
            os.rmdir(tmp)
        except OSError:
            pass
    return rc


if __name__ == "__main__":
    sys.exit(main())
