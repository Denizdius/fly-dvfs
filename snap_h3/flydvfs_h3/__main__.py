"""grokbot h3 controller (fork only, apl18 RTX 5090 first).

usage: python -m flydvfs_h3 --out DIR [--gpu 0] -- application args...

Signal: the free snap_h2 vLLM scheduler hook (hook/sitecustomize.py, 48-byte msgs
t, seq, total, decode_seqs, n_reqs, ctx_sum, waiting, running). NVML is used for clocks and power. There is no CUPTI, no GPM and no state carried over from earlier runs.
 - Start unlocked (100 %). Live measurement: sustained SM clock (median while util >= 60 %), then switch latency (first down/up switch).
 - State per control tick (25 ms): PREFILL if a recent step has prefill ratio > 0.1, or requests wait while running < max running seen.
   PREFILL -> 100 % (unlocked). Pure DECODE -> decode level (fraction of sustained, start 0.90).
 - Decode speed check, like-with-like: step time of pure-decode steps (dt to the next step) is matched against 100 % reference
   steps with the same running-requests bin (+-5 %), predicted at the same ctx_sum (linear fit dt~ctx over refs from the last REF_AGE s,
   or nearest-ctx +-10 %). Refs come from settled 100 % decode steps (after prefill) or from short REF probes (unlocked PROBE_S s).
   Every eval: slowdown of the current level. Trial one level lower (0.85, then 0.80 only if loss < 2 %); keep only if loss < TOL,
   else revert (with backoff). If the current level slows decode > UP_TOL, go up (to at most 0.95).
 - Optional prefill 0.95 probe (FLYDVFS_H3_PREFILL_PROBE=1, default off): matched prefill s/token by chunk-size bin, kept if loss < TOL.
 - Every level is held >= max(MIN_HOLD, measured switch latency). Down-switch needs DECODE_HYST s of pure decode.
 - Logs: steps.csv (every hook msg), nvml.csv (100 ms), h3_decisions.csv (every decision), h3_summary.json.
 - Clocks are always reset (locked clocks removed) at the end, on error and on SIGTERM.
"""
from __future__ import annotations
import argparse, bisect, csv, json, os, signal, socket, statistics as st, struct, subprocess, sys, tempfile, threading, time
from collections import deque
from pathlib import Path
import pynvml as N

E = os.environ.get
P = dict(
    tick=float(E("FLYDVFS_H3_TICK", "0.025")), ratio_thr=float(E("FLYDVFS_H3_RATIO", "0.1")),
    start=float(E("FLYDVFS_H3_START", "0.90")), lo=float(E("FLYDVFS_H3_LO", "0.85")), lo2=float(E("FLYDVFS_H3_LO2", "0.80")),
    hi=float(E("FLYDVFS_H3_HI", "0.95")), step=0.05, tol=float(E("FLYDVFS_H3_TOL", "0.025")), tol2=float(E("FLYDVFS_H3_TOL2", "0.02")),
    up_tol=float(E("FLYDVFS_H3_UP_TOL", "0.03")), min_hold=float(E("FLYDVFS_H3_MIN_HOLD", "0.5")),
    decode_hyst=float(E("FLYDVFS_H3_DECODE_HYST", "0.3")), probe_s=float(E("FLYDVFS_H3_PROBE_S", "1.0")),
    ref_age=float(E("FLYDVFS_H3_REF_AGE", "20")), eval_min_s=float(E("FLYDVFS_H3_EVAL_S", "3.0")), eval_min_n=int(E("FLYDVFS_H3_EVAL_N", "25")),
    stable_eval_s=float(E("FLYDVFS_H3_STABLE_EVAL_S", "12")), backoff=float(E("FLYDVFS_H3_BACKOFF", "30")),
    measure_s=float(E("FLYDVFS_H3_MEASURE_S", "3")), prefill_probe=E("FLYDVFS_H3_PREFILL_PROBE", "0") == "1",
    observe=E("FLYDVFS_H3_OBSERVE", "0") == "1")
FMT = struct.Struct("<dQIIIQII")
HOOK_DIR = str(Path(__file__).resolve().parent / "hook")


class Hook:
    """Receives scheduler-hook datagrams, writes steps.csv, keeps recent msgs and derived decode/prefill samples."""
    def __init__(self, path, out):
        self.path = path
        self.s = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
        self.s.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 8 << 20); self.s.bind(path); self.s.settimeout(0.2)
        self.f = open(out / "steps.csv", "w", newline=""); self.w = csv.writer(self.f)
        self.w.writerow(["t", "seq", "total_tokens", "decode_tokens", "prefill_tokens", "prefill_ratio", "n_reqs", "ctx_sum", "waiting", "running", "level"])
        self.lock = threading.Lock(); self.recent = deque(maxlen=4000); self.n = 0; self.last_seq = 0; self.first_t = None
        self.max_running = 0; self.prev = None; self.dec = deque(maxlen=20000); self.pre = deque(maxlen=5000)
        self.level_at = lambda t: (1.0, True)  # set by controller: (applied level, settled)
        self.stop = threading.Event(); self.th = threading.Thread(target=self.run, daemon=True); self.th.start()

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
            m = FMT.unpack(d); t, seq, tot, dec, nreq, ctx, nw, nr = m
            pre = tot - dec; ratio = pre / tot if tot else 0.0
            lvl, settled = self.level_at(t)
            self.w.writerow([f"{t:.6f}", seq, tot, dec, pre, f"{ratio:.6f}", nreq, ctx, nw, nr, lvl])
            with self.lock:
                if self.first_t is None:
                    self.first_t = t
                self.n += 1; self.last_seq = seq; self.max_running = max(self.max_running, nr)
                self.recent.append((t, ratio, nw, nr))
                p = self.prev
                if p is not None and seq == p[1] + 1:
                    dt = t - p[0]
                    if 0 < dt < 0.5 and p[7] == 1:  # p[7]: level settled at p's schedule time
                        if p[3] == p[2] and p[2] > 0:   # pure decode step (all reqs 1 token)
                            self.dec.append((p[0], dt, p[4], p[5], p[6]))
                        elif p[2] > 0 and (p[2] - p[3]) / p[2] > 0.9:
                            self.pre.append((p[0], dt / p[2], p[2], p[6]))
                self.prev = (t, seq, tot, dec, nreq, ctx, lvl, 1 if settled else 0)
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
        N.nvmlInit(); self.h = N.nvmlDeviceGetHandleByIndex(idx); self.lock = threading.Lock()
        mem_max = N.nvmlDeviceGetMaxClockInfo(self.h, N.NVML_CLOCK_MEM)
        try:
            self.supported = sorted(set(N.nvmlDeviceGetSupportedGraphicsClocks(self.h, mem_max)))
        except N.NVMLError:
            self.supported = []
        self.sm_max = N.nvmlDeviceGetMaxClockInfo(self.h, N.NVML_CLOCK_SM)
        self.locked = None; self.rows = deque(maxlen=100000); self.stop = threading.Event()
        self.f = open(out / "nvml.csv", "w", newline=""); self.w = csv.writer(self.f)
        self.w.writerow(["t", "power_w", "energy_mj", "sm_mhz", "mem_mhz", "util_gpu", "lock_mhz"])
        self.th = threading.Thread(target=self.run, daemon=True); self.th.start()

    def snap(self, mhz):
        if not self.supported:
            return int(mhz)
        i = bisect.bisect_right(self.supported, mhz) - 1
        return self.supported[max(i, 0)]

    def sm(self):
        with self.lock:
            return N.nvmlDeviceGetClockInfo(self.h, N.NVML_CLOCK_SM)

    def run(self):
        nxt = time.monotonic()
        while not self.stop.is_set():
            t = time.monotonic()
            try:
                with self.lock:
                    p = N.nvmlDeviceGetPowerUsage(self.h) / 1000; e = N.nvmlDeviceGetTotalEnergyConsumption(self.h)
                    sm = N.nvmlDeviceGetClockInfo(self.h, N.NVML_CLOCK_SM); mc = N.nvmlDeviceGetClockInfo(self.h, N.NVML_CLOCK_MEM)
                    u = N.nvmlDeviceGetUtilizationRates(self.h).gpu
                self.rows.append((t, p, sm, u)); self.w.writerow([f"{t:.4f}", f"{p:.2f}", e, sm, mc, u, self.locked or ""])
            except N.NVMLError:
                pass
            nxt += 0.1; d = nxt - time.monotonic()
            if d > 0:
                time.sleep(d)
            else:
                nxt = time.monotonic()

    def set_lock(self, mhz):
        with self.lock:
            if mhz is None:
                try:
                    N.nvmlDeviceResetGpuLockedClocks(self.h)
                except N.NVMLError_NotFound:
                    pass
            else:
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


def predict_ref(refs, nreq, ctx):
    """Predicted 100 % step time for a decode step with nreq running and ctx_sum ctx, from refs [(t, dt, nreq, ctx)]."""
    same = [r for r in refs if abs(r[2] - nreq) <= max(1, 0.05 * nreq)]
    if len(same) >= 8:
        xs = [r[3] for r in same]; ys = [r[1] for r in same]
        span = max(xs) - min(xs)
        if span > 0.05 * max(1, st.mean(xs)) and min(xs) <= ctx * 1.1 and max(xs) >= ctx * 0.9:
            mx, my = st.mean(xs), st.mean(ys)
            b = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / sum((x - mx) ** 2 for x in xs)
            return my + b * (ctx - mx)
    near = [r[1] for r in same if abs(r[3] - ctx) <= 0.1 * max(ctx, 1)]
    return st.median(near) if len(near) >= 3 else None


def main(argv=None):
    ap = argparse.ArgumentParser(); ap.add_argument("--out", type=Path, required=True); ap.add_argument("--gpu", type=int, default=0)
    ap.add_argument("command", nargs=argparse.REMAINDER); a = ap.parse_args(argv)
    cmd = [c for c in a.command if c != "--"]; out = a.out; out.mkdir(parents=True, exist_ok=True)
    tmp = tempfile.mkdtemp(prefix="h3-"); sock = os.path.join(tmp, "hook.sock")
    gpu = Gpu(a.gpu, out); gpu.reset(); hook = Hook(sock, out)
    log = open(out / "h3_decisions.csv", "w", newline=""); lw = csv.writer(log)
    lw.writerow(["t", "t_rel", "state", "level", "lock_mhz", "reason", "slowdown", "matched_n", "ref_n", "dec_tps", "ref_tps", "prefill_time_share", "running", "waiting"])
    S = dict(level=1.0, last_switch=-1e9, switches=0, sustained=None, latency_down=None, latency_up=None, settle=0.3,
             hist=[(0.0, 1.0, True)], level_time={}, state="start", decisions=[])
    t0 = time.monotonic()

    def level_at(t):
        h = S["hist"]
        for i in range(len(h) - 1, -1, -1):
            if h[i][0] <= t:
                return h[i][1], (t - h[i][0]) >= S["settle"]
        return 1.0, True
    hook.level_at = level_at

    def dlog(state, reason, slow="", mn="", rn="", dt="", rt="", share="", nr="", nw=""):
        t = time.monotonic()
        lw.writerow([f"{t:.4f}", f"{t - t0:.3f}", state, S["level"], gpu.locked or "", reason,
                     f"{slow:.4f}" if isinstance(slow, float) else slow, mn, rn,
                     f"{dt:.1f}" if isinstance(dt, float) else dt, f"{rt:.1f}" if isinstance(rt, float) else rt,
                     f"{share:.3f}" if isinstance(share, float) else share, nr, nw])
        log.flush()

    def apply(level, reason, force=False, **kw):
        now = time.monotonic()
        if level == S["level"]:
            return False
        hold = max(P["min_hold"], S["latency_down"] or 0, S["latency_up"] or 0)
        if not force and now - S["last_switch"] < hold:
            return False
        mhz = None if level >= 0.999 else gpu.snap(level * S["sustained"])
        if not P["observe"]:
            gpu.set_lock(mhz)
        S["level"] = level; S["last_switch"] = now; S["switches"] += 1; S["hist"].append((now, level, False))
        dlog(S["state"], reason, **kw)
        return True

    def measure_latency(level, key, timeout=1.5):
        target = None if level >= 0.999 else gpu.snap(level * S["sustained"])
        t1 = time.monotonic(); before = gpu.sm()
        apply(level, f"{key} latency probe", force=True)
        lat = None
        while time.monotonic() - t1 < timeout:
            c = gpu.sm()
            if (target is not None and c <= target + 15) or (target is None and c >= S["sustained"] - 30):
                lat = time.monotonic() - t1; break
            time.sleep(0.01)
        S[key] = round(lat if lat is not None else timeout, 3)
        S["settle"] = max(0.3, max(S["latency_down"] or 0, S["latency_up"] or 0) + 0.1)
        dlog(S["state"], f"{key}={S[key]} s from {before} MHz to {target or 'unlocked'}")

    stop = {"sig": False}
    def on_term(*_):
        stop["sig"] = True
    signal.signal(signal.SIGTERM, on_term)
    env = os.environ.copy(); env["FLYDVFS_HOOK_SOCK"] = sock
    env["PYTHONPATH"] = HOOK_DIR + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    proc = None; rc = 1
    summary = dict(params=P, gpu=N.nvmlDeviceGetName(gpu.h), sm_max=gpu.sm_max,
                   power_limit_w=N.nvmlDeviceGetEnforcedPowerLimit(gpu.h) / 1000, command=cmd)
    try:
        proc = subprocess.Popen(cmd, env=env)
        # 1) wait for the first scheduler step
        while proc.poll() is None and hook.first_t is None and not stop["sig"]:
            time.sleep(0.05)
        summary["first_step_after_launch_s"] = round(time.monotonic() - t0, 2)
        # 2) sustained SM clock, unlocked, while busy
        ts = time.monotonic()
        while proc.poll() is None and not stop["sig"]:
            time.sleep(0.25)
            busy = [r[2] for r in list(gpu.rows) if r[0] >= ts and r[3] >= 60]
            if time.monotonic() - ts >= P["measure_s"] and len(busy) >= 15:
                S["sustained"] = int(st.median(busy)); break
            if time.monotonic() - ts > 120:
                break
        S["sustained"] = S["sustained"] or gpu.sm_max
        summary["sustained_mhz"] = S["sustained"]
        S["state"] = "init"; dlog("init", f"sustained {S['sustained']} MHz, sm_max {gpu.sm_max}")
        dec_level = P["start"]; trial = None; floor_until = {}; last_eval = time.monotonic(); keep_streak = 0
        probe_until = 0.0; last_probe = -1e9; pf = dict(level=1.0, trial=False, done=not P["prefill_probe"])
        pre_t = dec_t = 0.0; last_tick = time.monotonic(); decode_since = None; lat_done = False
        while proc.poll() is None and not stop["sig"]:
            time.sleep(P["tick"]); now = time.monotonic(); dtk = now - last_tick; last_tick = now
            S["level_time"][S["level"]] = S["level_time"].get(S["level"], 0.0) + dtk
            with hook.lock:
                rec = [r for r in hook.recent if r[0] >= now - 0.15]
                last = hook.recent[-1] if hook.recent else None; maxr = hook.max_running
            if not rec:
                continue  # idle: keep level
            pf_now = any(r[1] > P["ratio_thr"] for r in rec) or (last and last[2] > 0 and last[3] < maxr)
            nr, nw = (last[3], last[2]) if last else ("", "")
            if pf_now:
                pre_t += dtk; decode_since = None
                if S["state"] != "prefill":
                    S["state"] = "prefill"
                apply(pf["level"], "prefill", nr=nr, nw=nw)
                continue
            dec_t += dtk
            if decode_since is None:
                decode_since = now
            if now - decode_since < P["decode_hyst"]:
                continue
            S["state"] = "decode"
            share = pre_t / max(pre_t + dec_t, 1e-9)
            if not lat_done:  # first decode phase: live switch latency down, then up, then start the decode level
                measure_latency(dec_level, "latency_down"); time.sleep(max(P["min_hold"], S["latency_down"]))
                measure_latency(1.0, "latency_up"); time.sleep(max(P["min_hold"], S["latency_up"]))
                lat_done = True; last_probe = time.monotonic(); last_eval = time.monotonic()
                summary["switch_latency_s"] = {"down": S["latency_down"], "up": S["latency_up"]}
                continue
            if now < probe_until:
                continue
            want = trial if trial is not None else dec_level
            if apply(want, "decode" + (" trial" if trial is not None else ""), nr=nr, nw=nw, share=share):
                continue
            if S["level"] != want:
                continue
            # evaluation: settled decode steps at this level since the last decision (accumulated across prefill interruptions)
            need = P["eval_min_s"] if keep_streak < 2 else P["stable_eval_s"]
            with hook.lock:
                dec = list(hook.dec)
            cur = [d for d in dec if d[0] >= last_eval and abs(d[4] - want) < 1e-6]
            refs = [d[:4] for d in dec if d[0] >= now - P["ref_age"] and d[4] >= 0.999]
            if len(cur) < P["eval_min_n"] or sum(d[1] for d in cur) < need:
                continue
            ratios = []
            for d in cur:
                pr = predict_ref(refs, d[2], d[3])
                if pr:
                    ratios.append(d[1] / pr)
            if len(ratios) < P["eval_min_n"] // 2:
                if now - last_probe > max(2 * P["probe_s"], 3.0):  # short 100 % REF probe
                    if apply(1.0, "ref probe", nr=nr, nw=nw, share=share, mn=len(ratios), rn=len(refs)):
                        probe_until = time.monotonic() + P["probe_s"] + S["settle"]; last_probe = time.monotonic()
                continue
            slow = st.median(ratios) - 1.0
            dtps = st.median([d[2] / d[1] for d in cur]); rtps = st.median([r[2] / r[1] for r in refs]) if refs else ""
            kw = dict(slow=slow, mn=len(ratios), rn=len(refs), dt=dtps, rt=rtps, share=share, nr=nr, nw=nw)
            if trial is not None:
                tol = P["tol2"] if trial < P["lo"] - 1e-6 else P["tol"]
                if slow < tol:
                    dec_level = trial; trial = None; keep_streak = 0; dlog("decode", f"trial {dec_level} kept", **kw)
                else:
                    floor_until[trial] = now + P["backoff"]; dlog("decode", f"trial {trial} rejected, back to {dec_level}", **kw)
                    trial = None; keep_streak = 0
            else:
                lower = round(dec_level - P["step"], 2)
                min_lv = P["lo2"] if dec_level <= P["lo"] + 1e-6 else P["lo"]
                if slow > P["up_tol"] and dec_level < P["hi"] - 1e-6:
                    dec_level = round(dec_level + P["step"], 2); keep_streak = 0; dlog("decode", f"slow > {P['up_tol']}: up to {dec_level}", **kw)
                elif lower >= min_lv - 1e-6 and slow < (P["tol2"] if lower < P["lo"] - 1e-6 else P["tol"]) / 2 and now >= floor_until.get(lower, 0):
                    trial = lower; keep_streak = 0; dlog("decode", f"try lower {lower}", **kw)
                else:
                    keep_streak += 1; dlog("decode", f"keep {dec_level}", **kw)
            last_eval = time.monotonic()
            # optional prefill 0.95 probe (default off)
            if not pf["done"]:
                with hook.lock:
                    pre = list(hook.pre)
                r1 = [p for p in pre if p[3] >= 0.999]; r95 = [p for p in pre if abs(p[3] - 0.95) < 1e-6]
                if not pf["trial"] and len(r1) >= 30:
                    pf.update(level=0.95, trial=True); dlog("prefill", "prefill probe 0.95 start")
                elif pf["trial"] and len(r95) >= 30:
                    rs = []
                    for p in r95:
                        m = [q[1] for q in r1 if abs(q[2] - p[2]) <= 0.1 * p[2]]
                        if len(m) >= 3:
                            rs.append(p[1] / st.median(m))
                    loss = st.median(rs) - 1 if len(rs) >= 10 else 1.0
                    pf.update(level=0.95 if loss < P["tol"] else 1.0, done=True)
                    dlog("prefill", f"prefill probe 0.95 {'kept' if loss < P['tol'] else 'rejected'}", slow=loss, mn=len(rs))
        rc = proc.wait() if proc.poll() is not None or not stop["sig"] else 143
    finally:
        gpu.reset(); S["level"] = 1.0
        dlog("end", "reset clocks (unlocked)")
        if proc is not None and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=20)
            except subprocess.TimeoutExpired:
                proc.kill(); proc.wait()
        if proc is not None:
            rc = proc.returncode if proc.returncode is not None else rc
        hook.close(); gpu.close(); log.close()
        rows = list(gpu.rows)
        e_j = sum((rows[i][0] - rows[i - 1][0]) * (rows[i][1] + rows[i - 1][1]) / 2 for i in range(1, len(rows)))
        tot = sum(S["level_time"].values()) or 1.0
        summary.update(rc=rc, switches=S["switches"], level_time_share={str(k): round(v / tot, 4) for k, v in sorted(S["level_time"].items())},
                       hook_msgs=hook.n, hook_missing=hook.last_seq - hook.n, energy_power_integral_j=round(e_j, 1),
                       wall_s=round(time.monotonic() - t0, 2), sustained_mhz=S["sustained"],
                       switch_latency_s={"down": S["latency_down"], "up": S["latency_up"]},
                       lock_after_reset=gpu.locked)
        (out / "h3_summary.json").write_text(json.dumps(summary, indent=1, default=str))
        try:
            N.nvmlShutdown()
        except N.NVMLError:
            pass
        os.rmdir(tmp) if os.path.isdir(tmp) and not os.listdir(tmp) else None
    return rc


if __name__ == "__main__":
    sys.exit(main())
