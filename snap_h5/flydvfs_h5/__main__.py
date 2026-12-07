"""grokbot h5 controller: GPU-agnostic A/B block sampler with separate prefill/decode caps.

usage: python -m flydvfs_h5 --out DIR [--gpu 0] -- application args...

Rule (no per-GPU constants):
- Starts unlocked (100%). Nothing is capped until the first vLLM scheduler step arrives from the hook
  (model load / warm-up stay uncapped). After the first step the sustained clock is measured for
  1.5 s at 100%, then both phases start at the prior cap 0.90 (fraction of the sustained clock).
- Dead time D = clock-follow latency + power-sensor lag (<= 1 s) + 0.1 s, measured on the first down switch;
  the latency is refined on the first busy up switch (D clamped 0.3..3 s). No A/B pair starts before D is known.
- A/B pair = one block at 100% and one block at the phase's current hold level (order alternates
  A->L / L->A to cancel drift). In each block the first D after a switch is discarded, then 2*D of that
  phase's own steps are measured: decode = time and joules per scheduler step, prefill = per prefill
  token (NVML energy counter).
  Pairs are rejected if the mean running count differs by more than 15% between the two blocks.
- A phase gets its own cap only if its stretches are longer than 3*D: prefill becomes separate once a
  prefill wave lasts > 3*D and goes back to shared if the median of the last 5 waves is <= 3*D.
  Decode owns the clock otherwise.
- Prior t = 1 + b(1/f - 1), P = 1 - k(1 - f^3) (b=0.4, k=0.6, weight of one pair). Each pair refits.
  Objective (Deniz 24 Nov): minimum EDP of that phase (energy x time), no slowdown limit; grid 0.50..1.0 (floor 0.50, Deniz 24 Nov)
  in 0.025 steps (FLYDVFS_H5_OBJECTIVE=energy5 restores min energy with <= 5% slowdown).
  After every pair the hold moves one step toward the fitted optimum when >= 2 pairs exist and the 95% CI
  half-width of the pair residuals around the fit is <= 4% for both time and energy (pooled over levels,
  so consecutive pairs can keep moving); settled when the optimum equals the hold and >= 2 pairs sit there.
- Sampling budget: a pair (about 6*D) may start only if total alternation time stays <= 15% of the
  elapsed generation time. Runs too short or noisy simply keep 0.90.
- Re-check a settled phase only when the running count or context changes > 20% from the value at
  settling, or every 30*D of that phase's time.
Logs: steps.csv, nvml.csv (100 ms, incl. energy counter), h5_decisions.csv, h5_summary.json.
Clocks are reset at the end, on error, and on SIGTERM.
"""
from __future__ import annotations
import argparse, bisect, csv, json, math, os, signal, socket, statistics as st, struct, subprocess, sys, tempfile, threading, time
from collections import deque
from pathlib import Path
import pynvml as N

E = os.environ.get
P = dict(
    tick=float(E("FLYDVFS_H5_TICK", "0.025")), ratio_thr=float(E("FLYDVFS_H5_RATIO", "0.1")),
    prior=float(E("FLYDVFS_H5_PRIOR", "0.90")), step=float(E("FLYDVFS_H5_STEP", "0.025")),
    floor=float(E("FLYDVFS_H5_FLOOR", "0.50")), slow=float(E("FLYDVFS_H5_SLOW", "0.05")),
    ci=float(E("FLYDVFS_H5_CI", "0.04")), objective=E("FLYDVFS_H5_OBJECTIVE", "edp"), budget=float(E("FLYDVFS_H5_BUDGET", "0.15")),
    recheck_d=float(E("FLYDVFS_H5_RECHECK_D", "30")), change=float(E("FLYDVFS_H5_CHANGE", "0.20")),
    match=float(E("FLYDVFS_H5_MATCH", "0.15")), d_default=float(E("FLYDVFS_H5_D0", "1.5")),
    measure_s=float(E("FLYDVFS_H5_MEASURE_S", "1.5")), clock_wait=float(E("FLYDVFS_H5_CLOCK_WAIT", "3.0")),
    prior_b=0.4, prior_k=0.6, prior_w=1.0, wave_gap=0.3,
    observe=E("FLYDVFS_H5_OBSERVE", "0") == "1")
FMT = struct.Struct("<dQIIIQII")
HOOK_DIR = str(Path(__file__).resolve().parent / "hook")


class Hook:
    """Receives scheduler-step datagrams; keeps every step (t, seq, tot, dec, nreq, ctx, nw, nr)."""
    def __init__(self, path, out, level_at):
        self.path = path
        self.s = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
        self.s.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 8 << 20)
        self.s.bind(path)
        self.s.settimeout(0.2)
        self.f = open(out / "steps.csv", "w", newline="")
        self.w = csv.writer(self.f)
        self.w.writerow(["t", "seq", "total_tokens", "decode_tokens", "prefill_tokens", "prefill_ratio", "n_reqs", "ctx_sum", "waiting", "running", "level"])
        self.lock = threading.Lock()
        self.steps = []
        self.n = 0
        self.last_seq = 0
        self.first_t = None
        self.level_at = level_at
        self.stop = threading.Event()
        self.th = threading.Thread(target=self.run, daemon=True)
        self.th.start()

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
            self.w.writerow([f"{t:.6f}", seq, tot, dec, pre, f"{(pre / tot if tot else 0):.6f}", nreq, ctx, nw, nr, self.level_at(t)])
            with self.lock:
                if self.first_t is None:
                    self.first_t = t
                self.n += 1
                self.last_seq = seq
                self.steps.append((t, seq, tot, dec, nreq, ctx, nw, nr))
            if self.n % 500 == 0:
                self.f.flush()

    def close(self):
        self.stop.set()
        self.th.join(timeout=2)
        self.f.close()
        self.s.close()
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
        self.th = threading.Thread(target=self.run, daemon=True)
        self.th.start()

    def snap(self, mhz):
        if not self.supported:
            return int(round(mhz))
        i = bisect.bisect_left(self.supported, mhz)
        cands = [self.supported[j] for j in (i - 1, i) if 0 <= j < len(self.supported)]
        return min(cands, key=lambda c: (abs(c - mhz), c))

    def sm(self):
        with self.lock:
            return N.nvmlDeviceGetClockInfo(self.h, N.NVML_CLOCK_SM)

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
        """Cumulative energy (J) at monotonic time t, linear interpolation of the 100 ms counter."""
        with self.lock:
            rows = self.rows
            n = len(rows)
            if n == 0:
                return None
            i = bisect.bisect_left(rows, (t,))
            if i <= 0:
                return rows[0][4]
            if i >= n:
                return None   # not sampled yet
            a, b = rows[i - 1], rows[i]
        if b[0] <= a[0]:
            return b[4]
        return a[4] + (b[4] - a[4]) * (t - a[0]) / (b[0] - a[0])

    def powers(self, t0, t1):
        with self.lock:
            i = bisect.bisect_left(self.rows, (t0,))
            j = bisect.bisect_left(self.rows, (t1,))
            return [(r[0], r[1]) for r in self.rows[i:j]]

    def set_lock(self, mhz):
        with self.lock:
            if mhz is None:
                try:
                    N.nvmlDeviceResetGpuLockedClocks(self.h)
                except N.NVMLError:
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
        self.stop.set()
        self.th.join(timeout=2)
        self.f.close()


GRID = [round(0.50 + 0.025 * i, 4) for i in range(21)]   # 0.50..1.00 (floor 0.50, Deniz 24 Nov)


def decode_clock_samples(rows, steps, t_from, pf_guard=0.5):
    """Sustained clock (audit 2026-12-07, same rule as flydvfs_gs.decode_clock_samples): SM clocks of NVML samples taken while the
    GPU ran decode only. Prefill runs at a lower clock under the power limit (apl10 2B LongBench ~1,020 vs 1,785 MHz), so the old
    median over the first 1.5 s of a prefill-heavy shape was the prefill clock and every h5 level was scaled to it. A sample counts
    when util >= 60 %, a step with more than one running request (not the 1-request warm-up) arrived in the 0.2 s before it, and
    no prefill step was logged in the pf_guard seconds before it (vLLM keeps two steps in flight)."""
    st_t = [x[0] for x in steps]
    pf_t = [x[0] for x in steps if x[2] > 0 and (x[2] - x[3]) / x[2] > P["ratio_thr"]]
    multi_t = [x[0] for x in steps if x[7] > 1]
    out = []
    for r in rows:
        ts = r[0]
        if ts < t_from or r[3] < 60:
            continue
        if bisect.bisect_right(multi_t, ts) - bisect.bisect_left(multi_t, ts - 0.2) == 0:
            continue
        if bisect.bisect_right(pf_t, ts) - bisect.bisect_left(pf_t, ts - pf_guard) > 0:
            continue
        out.append(r[2])
    return out


def fstar(pts, slow, floor):
    """pts: list of (f, rt, rp, w). Anchored fits t=1+b(1/f-1), P=1-k(1-f^3) with the prior as one pseudo-pair at 0.85."""
    x = [1 / 0.85 - 1]; y = [P["prior_b"] * x[0]]; w = [P["prior_w"]]
    u = [1 - 0.85 ** 3]; v = [P["prior_k"] * u[0]]
    for f, rt, rp, n in pts:
        x.append(1 / f - 1); y.append(rt - 1); w.append(n); u.append(1 - f ** 3); v.append(1 - rp)
    b = sum(wi * xi * yi for wi, xi, yi in zip(w, x, y)) / max(sum(wi * xi * xi for wi, xi in zip(w, x)), 1e-12)
    k = sum(wi * ui * vi for wi, ui, vi in zip(w, u, v)) / max(sum(wi * ui * ui for wi, ui in zip(w, u)), 1e-12)
    best, bestC = 1.0, 1.0
    for f in GRID:
        if f < floor - 1e-9:
            continue
        rt = 1 + b * (1 / f - 1); rp = 1 - k * (1 - f ** 3)
        if P["objective"] == "edp":
            cost = rt * rt * rp            # EDP ratio = (energy ratio) x (time ratio) = rt*rp*rt
        else:
            cost = rt * rp if rt <= 1 + slow + 1e-9 else 9.0
        if cost < bestC - 1e-9:
            best, bestC = f, cost
    return best, b, k


def ci_half(xs):
    if len(xs) < 2:
        return 1.0
    return 1.96 * st.stdev(xs) / math.sqrt(len(xs))


class Phase:
    def __init__(self, name, is_pf, f0):
        self.name = name; self.is_pf = is_pf; self.hold = f0
        self.data = {}            # level -> list of (rt, re)
        self.pairs = 0; self.rejects = 0; self.abandons = 0; self.moves = 0
        self.settled = False; self.settle_t = None; self.ref_run = None; self.ref_ctx = None
        self.next_check = 0.0; self.ph_time = 0.0
        self.pair = None          # dict(levels=[..], i=block index, blocks=[...], t0=start, cur=accumulator)
        self.order = 0
        self.target = f0; self.fit = (None, None)
        self.hist = []            # decisions (t_rel, hold)

    def want(self):
        if self.pair is not None:
            return self.pair["levels"][self.pair["i"]]
        return self.hold

    def state(self):
        if self.pairs < 2:
            return "fallback"
        return "settled" if self.settled else "moving"


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--gpu", type=int, default=0)
    ap.add_argument("command", nargs=argparse.REMAINDER)
    a = ap.parse_args(argv)
    cmd = [c for c in a.command if c != "--"]
    out = a.out
    out.mkdir(parents=True, exist_ok=True)
    tmp = tempfile.mkdtemp(prefix="h5-")
    sock = os.path.join(tmp, "hook.sock")
    gpu = Gpu(a.gpu, out)
    gpu.reset()
    S = dict(level=1.0, hist=[(0.0, 1.0)], switches=0, sustained=None, last_switch=-1e9, D=None,
             lat=[], lag=[], pending=[], awaiting=None, level_time={}, samp_t=0.0, t100=0.0)

    def level_at(t):
        h = S["hist"]
        for i in range(len(h) - 1, -1, -1):
            if h[i][0] <= t:
                return h[i][1]
        return 1.0
    hook = Hook(sock, out, level_at)
    log = open(out / "h5_decisions.csv", "w", newline="")
    lw = csv.writer(log)
    lw.writerow(["t", "t_rel", "phase", "event", "level", "lock_mhz", "hold_dec", "hold_pf", "pairs", "rt", "re", "hw_t", "hw_e",
                 "fstar", "b", "k", "running", "ctx", "samp_frac", "D", "reason"])
    t0 = time.monotonic()
    Dc = Phase("decode", False, P["prior"]); Fp = Phase("prefill", True, P["prior"])

    def dlog(phase, event, reason="", rt="", re_="", hwt="", hwe="", fs="", b="", k="", run="", ctx="", gen_t=None):
        t = time.monotonic()
        f = lambda v: f"{v:.4f}" if isinstance(v, float) else v
        sf = S["samp_t"] / gen_t if gen_t else ""
        lw.writerow([f"{t:.4f}", f"{t - t0:.3f}", phase, event, f"{S['level']:.4f}", gpu.locked or "", f"{Dc.hold:.4f}", f"{Fp.hold:.4f}",
                     f"{Dc.pairs}/{Fp.pairs}", f(rt), f(re_), f(hwt), f(hwe), f(fs), f(b), f(k), f(run), f(ctx), f(sf),
                     f(S["D"]) if S["D"] else "", reason])
        log.flush()

    def target_mhz(level):
        if level >= 0.999 or not S["sustained"]:
            return None
        return gpu.snap(level * S["sustained"])

    def apply(level, why):
        now = time.monotonic()
        level = round(level, 4)
        if abs(level - S["level"]) < 1e-6:
            return False
        mhz = target_mhz(level)
        if not P["observe"]:
            gpu.set_lock(mhz)
        else:
            gpu.locked = mhz
        prev = S["level"]
        S["level"] = level; S["last_switch"] = now; S["switches"] += 1
        S["hist"].append((now, level))
        # dead-time measurement on the first down and first up switch
        if S["awaiting"] is None and (not S["lat"] or (len(S["lat"]) == 1 and level > prev)):
            S["awaiting"] = dict(t=now, mhz=mhz, frm=gpu.sm(), p0=[p for _, p in gpu.powers(now - 1.0, now)], lat_only=bool(S["lat"]))
        dlog("ctl", "switch", f"{prev:.4f}->{level:.4f} {why}")
        return True

    def watch_dead_time(now):
        aw = S["awaiting"]
        if aw is not None and "follow" not in aw:
            c = gpu.sm()
            # unlock: followed once the clock has covered 60% of the way back to the sustained clock
            ok = (aw["mhz"] is None and c >= aw["frm"] + 0.6 * (S["sustained"] - aw["frm"])) or (aw["mhz"] is not None and abs(c - aw["mhz"]) <= 30)
            if not ok and now - aw["t"] > P["clock_wait"] and aw["lat_only"]:
                # up switch did not follow in time (typically the GPU went idle): discard, keep D from the down switch
                S["awaiting"] = None; S["lat"].append(None)
                dlog("ctl", "dead_time_skip", f"up switch not followed in {P['clock_wait']} s (util {gpu.rows[-1][3] if gpu.rows else '?'}%); D stays {S['D']}")
                return
            if ok or now - aw["t"] > P["clock_wait"]:
                aw["follow"] = now
                S["lat"].append(round(now - aw["t"], 3))
                if aw["lat_only"]:   # first up switch: latency only (a pair block may switch again inside 3 s)
                    S["awaiting"] = None
                    lags = [x for x in S["lag"] if x is not None]
                    D = max(x for x in S["lat"] if x is not None) + (max(lags) if lags else 0.3) + 0.1
                    S["D"] = round(min(3.0, max(0.3, D)), 3)
                    dlog("ctl", "dead_time", f"lat={S['lat']} lag={S['lag']} -> D={S['D']} (final)")
        elif aw is not None and now - aw["follow"] >= 3.0:
            ps = gpu.powers(aw["follow"], aw["follow"] + 3.0)
            p0 = st.median(aw["p0"]) if aw["p0"] else None
            lag = None
            if p0 and len(ps) >= 10:
                pend = st.median([p for t, p in ps if t >= aw["follow"] + 2.0] or [ps[-1][1]])
                if abs(p0 - pend) >= 0.03 * p0:
                    for t, p in ps:
                        if abs(p - pend) <= 0.25 * abs(p0 - pend):
                            lag = t - aw["follow"]; break
            if lag is not None:
                lag = min(lag, 1.0)   # NVML power/energy refresh is <= 1 s on all cards; longer = workload power noise
            S["lag"].append(round(lag, 3) if lag is not None else None)
            S["awaiting"] = None
            lags = [x for x in S["lag"] if x is not None]
            D = max(x for x in S["lat"] if x is not None) + (max(lags) if lags else 0.3) + 0.1
            S["D"] = round(min(3.0, max(0.3, D)), 3)
            dlog("ctl", "dead_time", f"lat={S['lat']} lag={S['lag']} -> D={S['D']} (down switch; refined on first up switch)")

    stop = {"sig": False}

    def on_term(*_):
        stop["sig"] = True
    signal.signal(signal.SIGTERM, on_term)
    env = os.environ.copy()
    env["FLYDVFS_HOOK_SOCK"] = sock
    env["PYTHONPATH"] = HOOK_DIR + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    proc = None
    rc = 1
    summary = dict(params=P, gpu=N.nvmlDeviceGetName(gpu.h), sm_max=gpu.sm_max,
                   power_limit_w=N.nvmlDeviceGetEnforcedPowerLimit(gpu.h) / 1000, command=cmd)
    waves = []
    pf_sep = False
    try:
        proc = subprocess.Popen(cmd, env=env)
        while proc.poll() is None and hook.first_t is None and not stop["sig"]:
            time.sleep(0.05)
        tg0 = time.monotonic()
        summary["first_step_after_launch_s"] = round(tg0 - t0, 2)
        dlog("ctl", "first_step", "hook active; capping may start")
        # sustained clock at 100% from decode samples only (audit 2026-12-07), then the prior; all-busy median = fallback after 30 s
        src = "sm_max (no busy samples)"; busy = []
        while proc.poll() is None and not stop["sig"]:
            time.sleep(0.1)
            with gpu.lock:
                rows = list(gpu.rows)
            with hook.lock:
                steps_now = list(hook.steps)
            busy = [r[2] for r in rows if r[0] >= tg0 and r[3] >= 60]
            dec_s = decode_clock_samples(rows, steps_now, tg0)
            if time.monotonic() - tg0 >= P["measure_s"] and len(dec_s) >= 10:
                S["sustained"] = int(st.median(dec_s)); src = f"decode samples ({len(dec_s)})"; break
            if time.monotonic() - tg0 > 30:
                break
        if not S["sustained"] and len(busy) >= 10:
            S["sustained"] = int(st.median(busy)); src = f"all busy samples ({len(busy)}), fallback: < 10 decode samples in 30 s"
        S["sustained"] = S["sustained"] or gpu.sm_max
        summary.update(sustained_mhz=S["sustained"], sustained_source=src, sustained_wait_s=round(time.monotonic() - tg0, 2),
                       busy_median_mhz=int(st.median(busy)) if busy else None)
        dlog("ctl", "sustained", f"sustained {S['sustained']} MHz sm_max {gpu.sm_max} from {src}")
        apply(P["prior"], "prior")
        idx = 0                      # next step to process (needs the following step for dt)
        wave_on = False; wave_t0 = 0.0; last_pf_t = -1e9
        run_hist = deque(maxlen=200); ctx_hist = deque(maxlen=200)
        last_tick = time.monotonic()

        def owner():
            return Fp if (pf_sep and wave_on) else Dc

        def finish_pair(C, now):
            bl = C.pair["blocks"]
            A = [b for b in bl if b["level"] >= 0.999][0]; L = [b for b in bl if b["level"] < 0.999][0]
            C.pair = None
            ra, rl = A["run"] / max(A["n"], 1), L["run"] / max(L["n"], 1)
            if abs(ra - rl) > P["match"] * max(ra, 1):
                C.rejects += 1
                dlog(C.name, "reject", f"running {ra:.1f} vs {rl:.1f}", run=rl, gen_t=now - tg0)
                return
            if C.is_pf:   # prefill: time and energy per prefill token
                rt = (L["dt"] / L["tok"]) / (A["dt"] / A["tok"])
                re_ = (L["E"] / L["tok"]) / (A["E"] / A["tok"])
            else:         # decode: per scheduler step (step time barely depends on the running count; per token would)
                rt = (L["dt"] / L["n"]) / (A["dt"] / A["n"])
                re_ = (L["E"] / L["n"]) / (A["E"] / A["n"])
            lvl = L["level"]
            C.data.setdefault(lvl, []).append((rt, re_)); C.pairs += 1
            pts = [(f, st.mean(x[0] for x in v), st.mean(x[1] / x[0] for x in v), len(v)) for f, v in C.data.items()]
            fs, b, k = fstar(pts, P["slow"], P["floor"])
            d = C.data[C.hold] if C.hold in C.data else []
            # model check: residuals of every pair against the refitted curve (pooled over levels, so a move
            # does not need two fresh pairs at the new level before the next decision)
            allp = [(f, x[0], x[1]) for f, v in C.data.items() for x in v]
            res_t = [rt_ - (1 + b * (1 / f - 1)) for f, rt_, _ in allp]
            res_e = [re2 - (1 + b * (1 / f - 1)) * (1 - k * (1 - f ** 3)) for f, _, re2 in allp]
            hwt = ci_half(res_t); hwe = ci_half(res_e)
            C.target = fs; C.fit = (b, k)
            ev, why = "pair", f"level {lvl:.4f} hold {C.hold:.4f}"
            if fs == C.hold and len(d) < 2:
                pass                      # optimum = hold, but not yet confirmed by two pairs at the hold
            elif len(allp) >= 2 and max(hwt, hwe) <= P["ci"]:
                if abs(fs - C.hold) >= P["step"] - 1e-6:
                    new = round(C.hold + (P["step"] if fs > C.hold else -P["step"]), 4)
                    new = max(P["floor"], min(1.0 - P["step"], new))
                    if target_mhz(new) == target_mhz(C.hold) and P["floor"] < new < 1.0 - P["step"]:
                        new = round(new + (P["step"] if fs > C.hold else -P["step"]), 4)
                    C.hold = new; C.moves += 1; C.settled = False; ev = "move"; why += f" -> {new:.4f}"
                else:
                    C.settled = True; C.settle_t = now
                    C.ref_run = st.mean(run_hist) if run_hist else None
                    C.ref_ctx = st.mean(ctx_hist) if ctx_hist else None
                    C.next_check = C.ph_time + P["recheck_d"] * S["D"]
                    ev = "settle"
            C.hist.append((round(now - t0, 2), C.hold))
            dlog(C.name, ev, why, rt=rt, re_=re_, hwt=hwt, hwe=hwe, fs=fs, b=b, k=k, run=rl, gen_t=now - tg0)

        while proc.poll() is None and not stop["sig"]:
            time.sleep(P["tick"])
            now = time.monotonic()
            el = now - last_tick; last_tick = now
            S["level_time"][S["level"]] = S["level_time"].get(S["level"], 0.0) + el
            if S["level"] >= 0.999:
                S["t100"] += el
            watch_dead_time(now)
            with hook.lock:
                new = hook.steps[idx:]
            with gpu.lock:
                t_nv = gpu.rows[-1][0] if gpu.rows else 0.0
            # process steps that have a successor (dt known) and whose end is covered by the energy counter
            m = 0
            while m + 1 < len(new) and new[m + 1][0] <= t_nv:
                m += 1
            for j in range(m):
                s, s2 = new[j], new[j + 1]
                idx += 1
                t, seq, tot, dec, nreq, ctx, nw, nr = s
                dt = s2[0] - t
                is_pf = tot > 0 and (tot - dec) / tot > P["ratio_thr"]
                run_hist.append(nr); ctx_hist.append(ctx)
                # prefill waves
                if is_pf:
                    if not wave_on:
                        wave_on = True; wave_t0 = t
                    last_pf_t = t
                    if not pf_sep and S["D"] and (t - wave_t0) > 3 * S["D"]:
                        pf_sep = True
                        dlog("prefill", "separate", f"wave {t - wave_t0:.2f}s > 3D")
                elif wave_on and (t - last_pf_t) >= P["wave_gap"]:
                    wave_on = False; waves.append(round(last_pf_t - wave_t0, 3))
                    if pf_sep and len(waves) >= 3 and st.median(waves[-5:]) <= 3 * (S["D"] or P["d_default"]):
                        pf_sep = False
                        if Fp.pair is not None:
                            Fp.pair = None; Fp.abandons += 1
                        dlog("prefill", "shared", f"median wave {st.median(waves[-5:]):.2f}s <= 3D")
                if not (0 < dt < 2.0) or s2[1] != seq + 1:
                    continue
                if owner().pair is not None:   # alternation time = generation time spent while the clock owner runs a pair
                    S["samp_t"] += dt
                Cs = Fp if (is_pf and pf_sep) else (Dc if not is_pf else None)
                if Cs is None:
                    continue
                Cs.ph_time += dt
                pr = Cs.pair
                if pr is None or S["D"] is None:
                    continue
                lvl = pr["levels"][pr["i"]]
                if abs(level_at(t) - lvl) > 1e-6 or (t - S["last_switch"]) < S["D"]:
                    continue
                e0 = gpu.energy_at(t); e1 = gpu.energy_at(t + dt)
                if e0 is None or e1 is None:
                    continue
                cur = pr["cur"]
                cur["dt"] += dt; cur["tok"] += tot; cur["E"] += e1 - e0; cur["run"] += nr; cur["n"] += 1
                if cur["dt"] >= 2 * S["D"] and cur["tok"] > 0:
                    pr["blocks"].append(cur)
                    pr["i"] += 1
                    if pr["i"] >= len(pr["levels"]):
                        finish_pair(Cs, t + dt)
                    else:
                        pr["cur"] = dict(level=pr["levels"][pr["i"]], dt=0.0, tok=0, E=0.0, run=0.0, n=0)
            # pair start / recheck for the clock owner
            C = owner()
            gen_t = now - tg0
            if C.pair is None and S["D"] is not None and S["awaiting"] is None:
                need = not C.settled
                if C.settled:
                    rn = st.mean(run_hist) if run_hist else 0; cx = st.mean(ctx_hist) if ctx_hist else 0
                    if (C.ref_run and abs(rn - C.ref_run) > P["change"] * max(C.ref_run, 1)) or \
                       (C.ref_ctx and abs(cx - C.ref_ctx) > P["change"] * max(C.ref_ctx, 1)) or C.ph_time >= C.next_check:
                        need = True; C.settled = False
                        dlog(C.name, "recheck", f"run {rn:.0f} ctx {cx:.0f} ph_time {C.ph_time:.1f}", gen_t=gen_t)
                if need and S["samp_t"] + 6 * S["D"] <= P["budget"] * gen_t:
                    lv = [1.0, C.hold] if C.order % 2 == 0 else [C.hold, 1.0]
                    C.order += 1
                    C.pair = dict(levels=lv, i=0, blocks=[], t0=now, cur=dict(level=lv[0], dt=0.0, tok=0, E=0.0, run=0.0, n=0))
                    dlog(C.name, "pair_start", f"levels {lv}", gen_t=gen_t)
            for X in (Dc, Fp):
                if X.pair is not None and now - X.pair["t0"] > max(60.0, 40 * (S["D"] or 1.5)):
                    X.pair = None; X.abandons += 1
                    dlog(X.name, "abandon", "pair took too long", gen_t=gen_t)
            if S["awaiting"] is None or "follow" in S["awaiting"]:
                apply(owner().want(), owner().name)
        rc = proc.wait() if proc.poll() is not None or not stop["sig"] else 143
    except Exception as exc:
        dlog("ctl", "error", repr(exc))
        raise
    finally:
        gpu.reset()
        S["level"] = 1.0
        dlog("ctl", "end", "reset clocks (unlocked)")
        if proc is not None and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=20)
            except subprocess.TimeoutExpired:
                proc.kill(); proc.wait()
        if proc is not None and proc.returncode is not None:
            rc = proc.returncode
        hook.close()
        time.sleep(0.2)
        gpu.close()
        log.close()
        with hook.lock:
            steps = list(hook.steps)
        gen = {}
        if len(steps) >= 2:
            ta, tb = steps[0][0], steps[-1][0]
            ea, eb = gpu.energy_at(ta), gpu.energy_at(tb)
            gen = dict(gen_window_s=round(tb - ta, 2), gen_window_energy_j=round(eb - ea, 1) if ea is not None and eb is not None else None)
        rows = gpu.rows
        e_all = rows[-1][4] - rows[0][4] if len(rows) >= 2 else None
        tot = sum(S["level_time"].values()) or 1.0
        gt = gen.get("gen_window_s") or 1.0
        summary.update(rc=rc, switches=S["switches"], D=S["D"], switch_latency_s=S["lat"], sensor_lag_s=S["lag"],
                       decode_level=Dc.hold, decode_state=Dc.state(), decode_pairs=Dc.pairs, decode_rejects=Dc.rejects,
                       decode_moves=Dc.moves, decode_target=Dc.target, decode_fit_bk=Dc.fit,
                       decode_data={str(k): [[round(x, 4) for x in r] for r in v] for k, v in Dc.data.items()},
                       prefill_mode="separate" if pf_sep else ("separate_then_shared" if Fp.pairs else "shared"),
                       prefill_level=Fp.hold if (pf_sep or Fp.pairs) else None, prefill_state=Fp.state(), prefill_pairs=Fp.pairs,
                       prefill_rejects=Fp.rejects, prefill_moves=Fp.moves, prefill_target=Fp.target, prefill_fit_bk=Fp.fit,
                       prefill_data={str(k): [[round(x, 4) for x in r] for r in v] for k, v in Fp.data.items()},
                       abandons=Dc.abandons + Fp.abandons, n_waves=len(waves), median_wave_s=st.median(waves) if waves else None,
                       sampling_s=round(S["samp_t"], 2), sampling_frac_gen=round(S["samp_t"] / gt, 4),
                       at100_frac=round(S["t100"] / tot, 4),
                       level_time_share={str(k): round(v / tot, 4) for k, v in sorted(S["level_time"].items())},
                       hook_msgs=hook.n, hook_missing=hook.last_seq - hook.n, energy_counter_total_j=round(e_all, 1) if e_all else None,
                       wall_s=round(time.monotonic() - t0, 2), lock_after_reset=gpu.locked, **gen)
        (out / "h5_summary.json").write_text(json.dumps(summary, indent=1, default=str))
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
