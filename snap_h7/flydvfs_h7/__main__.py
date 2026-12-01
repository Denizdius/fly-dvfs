"""grokbot h7 controller: model-free neighbor-pair EDP search with separate prefill/decode caps.

usage: python -m flydvfs_h7 --out DIR [--gpu 0] [--max-mhz 3150] [--start 0.85] -- application args...

Same plumbing as h5 (vLLM scheduler hook, prefill detection, 100 ms NVML sampling with energy counter,
dead time D, clock reset at the end / on error / on SIGTERM). What changes (Deniz t349u/t378u):
- Levels are fractions of the card's MAX SM clock (--max-mhz / FLYDVFS_H7_MAX_MHZ, default NVML max):
  A100 1410, RTX 4070 Ti 3150, RTX PRO 6000 2430. Floor 0.50, ceiling 0.975: no block ever runs at 100%.
- Free first jump: at the first vLLM scheduler step both phases go straight to `start` (0.90; 0.85 on the
  4070 Ti). Model load and warm-up stay at 100%; there is no 100% measurement window after that.
- A/B pair = current hold H vs one neighbor C (order alternates). Each block discards D after the switch, then
  measures 2*D of that phase's own steps (decode: time and joules per scheduler step; prefill: per prefill
  token). Pair gain g = 1 - EDP(C)/EDP(H) with EDP = (J/unit) x (s/unit). Pairs are rejected when the mean
  running count differs by more than 15% (|r_a - r_b| > 0.15*max(r_a,1)).
- Move to C when the mean gain >= 0.5% and the 95% CI (1.96*sd/sqrt(n), n >= 2) excludes 0; reject C when
  mean + CI < 0.5% or after 6 pairs. 5% steps while descending, 2.5% once a confirmed move gained < 2% (and a
  rejected 5% neighbor is retried at 2.5%). Up only with the same confirmation (see search.py).
- Testing budget: a pair (about 6*D) starts only if total pair time (both blocks) stays <= 15% of elapsed
  generation time. Re-search a settled phase only when its running count or context changes > 20%.
- Prefill gets its own search when its waves last > 3*D (h5 rule); on a prefill burst the clock snaps to the
  prefill cap and returns to the decode hold afterwards.
- Model-free: no b/k prior is used (logged as unused in the summary).
- D: measured on the first down switch made while the GPU is busy and refined on the first up switch
  (clamped 0.3..3 s). Until then a provisional D = 1.5 s is used for block discard/measure lengths.
Logs: steps.csv, nvml.csv, h7_decisions.csv, h7_summary.json."""
from __future__ import annotations
import argparse, bisect, csv, json, math, os, signal, socket, statistics as st, struct, subprocess, sys, tempfile, threading, time
from collections import deque
from pathlib import Path
import pynvml as N
from .search import Search

E = os.environ.get
P = dict(
    tick=float(E("FLYDVFS_H7_TICK", "0.025")), ratio_thr=float(E("FLYDVFS_H7_RATIO", "0.1")),
    start=float(E("FLYDVFS_H7_START", "0.90")), max_mhz=int(E("FLYDVFS_H7_MAX_MHZ", "0")) or None,
    big=float(E("FLYDVFS_H7_BIG", "0.05")), small=float(E("FLYDVFS_H7_SMALL", "0.025")),
    small_below=float(E("FLYDVFS_H7_SMALL_BELOW", "0.02")), thr=float(E("FLYDVFS_H7_THR", "0.005")),
    z=float(E("FLYDVFS_H7_Z", "1.96")), min_pairs=int(E("FLYDVFS_H7_MIN_PAIRS", "2")), max_pairs=int(E("FLYDVFS_H7_MAX_PAIRS", "6")),
    floor=float(E("FLYDVFS_H7_FLOOR", "0.50")), ceil=float(E("FLYDVFS_H7_CEIL", "0.975")),
    budget=float(E("FLYDVFS_H7_BUDGET", "0.15")), change=float(E("FLYDVFS_H7_CHANGE", "0.20")),
    match=float(E("FLYDVFS_H7_MATCH", "0.15")), d_default=float(E("FLYDVFS_H7_D0", "1.5")),
    clock_wait=float(E("FLYDVFS_H7_CLOCK_WAIT", "3.0")), wave_gap=0.3,
    prior="none (model-free; static fits for reference only: A100 b~0.40, RTX 4070 Ti b~0.19)",
    observe=E("FLYDVFS_H7_OBSERVE", "0") == "1")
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



class Phase:
    def __init__(self, name, is_pf, same):
        self.name = name; self.is_pf = is_pf
        self.s = Search(start=P["start"], floor=P["floor"], ceil=P["ceil"], big=P["big"], small=P["small"],
                        small_below=P["small_below"], thr=P["thr"], z=P["z"], min_pairs=P["min_pairs"],
                        max_pairs=P["max_pairs"], same=same)
        self.pairs = 0; self.rejects = 0; self.abandons = 0
        self.ref_run = None; self.ref_ctx = None; self.ph_time = 0.0
        self.pair = None          # dict(levels=[..], hold=H, cand=C, i=block index, blocks=[...], t0=start, cur=accumulator)
        self.order = 0
        self.data = []            # (t_rel, hold, cand, rt, re, gain)
        self.hist = []            # (t_rel, hold)

    @property
    def hold(self):
        return self.s.hold

    def want(self):
        if self.pair is not None:
            return self.pair["levels"][self.pair["i"]]
        return self.s.hold

    def state(self):
        if self.s.state == "settled":
            return "settled"
        return "searching" if self.pairs else "start"


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--gpu", type=int, default=0)
    ap.add_argument("--max-mhz", type=int, default=None, help="cap reference = card MAX SM clock (default NVML max)")
    ap.add_argument("--start", type=float, default=None, help="free first jump level (default 0.90)")
    ap.add_argument("command", nargs=argparse.REMAINDER)
    a = ap.parse_args(argv)
    if a.max_mhz:
        P["max_mhz"] = a.max_mhz
    if a.start:
        P["start"] = a.start
    cmd = [c for c in a.command if c != "--"]
    out = a.out
    out.mkdir(parents=True, exist_ok=True)
    tmp = tempfile.mkdtemp(prefix="h7-")
    sock = os.path.join(tmp, "hook.sock")
    gpu = Gpu(a.gpu, out)
    gpu.reset()
    REF = P["max_mhz"] or gpu.sm_max
    P["max_mhz"] = REF
    S = dict(level=1.0, hist=[(0.0, 1.0)], switches=0, last_switch=-1e9, D=P["d_default"], D_final=False,
             lat=[], lag=[], awaiting=None, level_time={}, samp_t=0.0, t100=0.0)

    def level_at(t):
        h = S["hist"]
        for i in range(len(h) - 1, -1, -1):
            if h[i][0] <= t:
                return h[i][1]
        return 1.0
    hook = Hook(sock, out, level_at)
    log = open(out / "h7_decisions.csv", "w", newline="")
    lw = csv.writer(log)
    lw.writerow(["t", "t_rel", "phase", "event", "level", "lock_mhz", "hold_dec", "hold_pf", "pairs", "cand", "rt", "re", "gain",
                 "n", "mean_gain", "ci_half", "running", "samp_frac", "D", "reason"])
    t0 = time.monotonic()

    def target_mhz(level):
        if level >= 0.999:
            return None
        return gpu.snap(level * REF)

    same = lambda x, y: target_mhz(x) == target_mhz(y)
    Dc = Phase("decode", False, same); Fp = Phase("prefill", True, same)

    def dlog(phase, event, reason="", cand="", rt="", re_="", g="", n="", m="", h="", run="", gen_t=None):
        t = time.monotonic()
        f = lambda v: f"{v:.4f}" if isinstance(v, float) else v
        sf = S["samp_t"] / gen_t if gen_t else ""
        lw.writerow([f"{t:.4f}", f"{t - t0:.3f}", phase, event, f"{S['level']:.4f}", gpu.locked or "", f"{Dc.hold:.4f}", f"{Fp.hold:.4f}",
                     f"{Dc.pairs}/{Fp.pairs}", f(cand), f(rt), f(re_), f(g), n, f(m), f(h), f(run), f(sf),
                     f"{S['D']:.3f}" + ("" if S["D_final"] else "p"), reason])
        log.flush()

    def busy_recent(now):
        with gpu.lock:
            us = [r[3] for r in gpu.rows if r[0] >= now - 1.0]
        return len(us) >= 5 and st.median(us) >= 60

    def apply(level, why):
        now = time.monotonic()
        level = round(level, 4)
        if abs(level - S["level"]) < 1e-6:
            return False
        mhz = target_mhz(level)
        frm = gpu.sm()
        if not P["observe"]:
            gpu.set_lock(mhz)
        else:
            gpu.locked = mhz
        prev = S["level"]
        S["level"] = level; S["last_switch"] = now; S["switches"] += 1
        S["hist"].append((now, level))
        # dead time: first down switch made while busy, then the first up switch (latency only)
        if S["awaiting"] is None and mhz is not None and busy_recent(now) and \
           ((not S["lat"] and level < prev) or (len(S["lat"]) == 1 and level > prev)):
            S["awaiting"] = dict(t=now, mhz=mhz, frm=frm, down=level < prev,
                                 p0=[p for _, p in gpu.powers(now - 1.0, now)], lat_only=bool(S["lat"]))
        dlog("ctl", "switch", f"{prev:.4f}->{level:.4f} ({mhz or 'unlocked'} MHz) {why}")
        return True

    def set_D():
        lags = [x for x in S["lag"] if x is not None]
        lats = [x for x in S["lat"] if x is not None]
        D = max(lats) + (max(lags) if lags else 0.3) + 0.1
        S["D"] = round(min(3.0, max(0.3, D)), 3); S["D_final"] = True

    def watch_dead_time(now):
        aw = S["awaiting"]
        if aw is not None and "follow" not in aw:
            c = gpu.sm()
            # followed: down = clock at or below the new lock (a lock above the natural clock follows at once);
            # up = clock covered 60% of the way to the new lock
            ok = (c <= aw["mhz"] + 30) if aw["down"] else (c >= aw["frm"] + 0.6 * (aw["mhz"] - aw["frm"]))
            if not ok and now - aw["t"] > P["clock_wait"] and aw["lat_only"]:
                S["awaiting"] = None; S["lat"].append(None)
                dlog("ctl", "dead_time_skip", f"up switch not followed in {P['clock_wait']} s; D stays {S['D']}")
                return
            if ok or now - aw["t"] > P["clock_wait"]:
                aw["follow"] = now
                S["lat"].append(round(now - aw["t"], 3))
                if aw["lat_only"]:
                    S["awaiting"] = None; set_D()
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
                lag = min(lag, 1.0)
            S["lag"].append(round(lag, 3) if lag is not None else None)
            S["awaiting"] = None; set_D()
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
    summary = dict(controller="h7", params=dict(P), gpu=N.nvmlDeviceGetName(gpu.h), sm_max_nvml=gpu.sm_max, max_ref_mhz=REF,
                   power_limit_w=N.nvmlDeviceGetEnforcedPowerLimit(gpu.h) / 1000, command=cmd)
    waves = []
    pf_sep = False
    tg0 = time.monotonic()
    try:
        proc = subprocess.Popen(cmd, env=env)
        while proc.poll() is None and hook.first_t is None and not stop["sig"]:
            time.sleep(0.05)
        tg0 = time.monotonic()
        summary["first_step_after_launch_s"] = round(tg0 - t0, 2)
        dlog("ctl", "first_step", f"hook active; free first jump to {P['start']:.3f} x {REF} MHz")
        apply(P["start"], "free first jump")
        idx = 0
        wave_on = False; wave_t0 = 0.0; last_pf_t = -1e9
        run_hist = deque(maxlen=200); ctx_hist = deque(maxlen=200)
        last_tick = time.monotonic()

        def owner():
            return Fp if (pf_sep and wave_on) else Dc

        def finish_pair(C, now):
            pr = C.pair; bl = pr["blocks"]; C.pair = None
            H = [b for b in bl if abs(b["level"] - pr["hold"]) < 1e-6][0]; L = [b for b in bl if abs(b["level"] - pr["cand"]) < 1e-6][0]
            ra, rl = H["run"] / max(H["n"], 1), L["run"] / max(L["n"], 1)
            gen_t = now - tg0
            if abs(ra - rl) > P["match"] * max(ra, 1):
                C.rejects += 1
                dlog(C.name, "reject", f"running {ra:.1f} vs {rl:.1f}", cand=pr["cand"], run=rl, gen_t=gen_t)
                return
            if pr["hold"] != C.s.hold or pr["cand"] != C.s.cand:
                C.abandons += 1
                dlog(C.name, "stale", "search moved during the pair", cand=pr["cand"], gen_t=gen_t)
                return
            u = "tok" if C.is_pf else "n"      # decode: per scheduler step; prefill: per prefill token
            rt = (L["dt"] / L[u]) / (H["dt"] / H[u])
            re_ = (L["E"] / L[u]) / (H["E"] / H[u])
            g = 1.0 - rt * re_
            C.pairs += 1
            C.data.append((round(now - t0, 2), pr["hold"], pr["cand"], round(rt, 4), round(re_, 4), round(g, 4)))
            ev = C.s.add(g)
            n, m, h = len(C.s.gains), None, None
            last = C.s.log[-1] if C.s.log else None
            if ev in ("move", "reject", "refine", "settle", "try_up") and last and last[0] in ("move", "reject"):
                n, m, h = last[3], last[4], last[5]
            elif ev == "pair":
                n, m, h = C.s.stats()
            if C.s.state == "settled":
                C.ref_run = st.mean(run_hist) if run_hist else None
                C.ref_ctx = st.mean(ctx_hist) if ctx_hist else None
            C.hist.append((round(now - t0, 2), C.s.hold))
            dlog(C.name, ev, f"hold {pr['hold']:.4f} cand {pr['cand']:.4f} -> hold {C.s.hold:.4f} step {C.s.step:.3f} mode {C.s.mode}",
                 cand=pr["cand"], rt=rt, re_=re_, g=g, n=n, m=m, h=(h if h is None or h != float("inf") else ""), run=rl, gen_t=gen_t)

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
                if is_pf:
                    if not wave_on:
                        wave_on = True; wave_t0 = t
                    last_pf_t = t
                    if not pf_sep and S["D_final"] and (t - wave_t0) > 3 * S["D"]:
                        pf_sep = True
                        dlog("prefill", "separate", f"wave {t - wave_t0:.2f}s > 3D")
                elif wave_on and (t - last_pf_t) >= P["wave_gap"]:
                    wave_on = False; waves.append(round(last_pf_t - wave_t0, 3))
                    if pf_sep and len(waves) >= 3 and st.median(waves[-5:]) <= 3 * S["D"]:
                        pf_sep = False
                        if Fp.pair is not None:
                            Fp.pair = None; Fp.abandons += 1
                        dlog("prefill", "shared", f"median wave {st.median(waves[-5:]):.2f}s <= 3D")
                if not (0 < dt < 2.0) or s2[1] != seq + 1:
                    continue
                if owner().pair is not None:
                    S["samp_t"] += dt
                Cs = Fp if (is_pf and pf_sep) else (Dc if not is_pf else None)
                if Cs is None:
                    continue
                Cs.ph_time += dt
                pr = Cs.pair
                if pr is None:
                    continue
                lvl = pr["levels"][pr["i"]]
                if abs(level_at(t) - lvl) > 1e-6 or (t - S["last_switch"]) < S["D"]:
                    continue
                e0 = gpu.energy_at(t); e1 = gpu.energy_at(t + dt)
                if e0 is None or e1 is None:
                    continue
                cur = pr["cur"]
                cur["dt"] += dt; cur["tok"] += (tot - dec) if Cs.is_pf else tot; cur["E"] += e1 - e0; cur["run"] += nr; cur["n"] += 1
                if cur["dt"] >= 2 * S["D"] and cur["tok"] > 0:
                    pr["blocks"].append(cur)
                    pr["i"] += 1
                    if pr["i"] >= len(pr["levels"]):
                        finish_pair(Cs, t + dt)
                    else:
                        pr["cur"] = dict(level=pr["levels"][pr["i"]], dt=0.0, tok=0, E=0.0, run=0.0, n=0)
            C = owner()
            gen_t = now - tg0
            if C.pair is None and S["awaiting"] is None:
                if C.s.state == "settled":
                    rn = st.mean(run_hist) if run_hist else 0; cx = st.mean(ctx_hist) if ctx_hist else 0
                    if (C.ref_run and abs(rn - C.ref_run) > P["change"] * max(C.ref_run, 1)) or \
                       (C.ref_ctx and abs(cx - C.ref_ctx) > P["change"] * max(C.ref_ctx, 1)):
                        C.s.recheck(f"run {C.ref_run:.0f}->{rn:.0f} ctx {C.ref_ctx or 0:.0f}->{cx:.0f}")
                        dlog(C.name, "recheck", f"run {rn:.0f} ctx {cx:.0f}", gen_t=gen_t)
                if C.s.state == "search" and S["samp_t"] + 6 * S["D"] <= P["budget"] * gen_t:
                    cand = C.s.next_cand()
                    if cand is None:
                        if C.s.state == "settled":
                            C.ref_run = st.mean(run_hist) if run_hist else None
                            C.ref_ctx = st.mean(ctx_hist) if ctx_hist else None
                            dlog(C.name, "settle", C.s.log[-1][-1] if C.s.log else "", gen_t=gen_t)
                    else:
                        H = C.s.hold
                        lv = [H, cand] if C.order % 2 == 0 else [cand, H]
                        C.order += 1
                        C.pair = dict(levels=lv, hold=H, cand=cand, i=0, blocks=[], t0=now,
                                      cur=dict(level=lv[0], dt=0.0, tok=0, E=0.0, run=0.0, n=0))
                        dlog(C.name, "pair_start", f"levels {lv} step {C.s.step:.3f} mode {C.s.mode}", cand=cand, gen_t=gen_t)
            for X in (Dc, Fp):
                if X.pair is not None and now - X.pair["t0"] > max(60.0, 40 * S["D"]):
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
        pct = lambda lv: None if lv is None else round(100 * lv, 1)
        mhz = lambda lv: None if lv is None else target_mhz(lv)
        summary.update(rc=rc, switches=S["switches"], D=S["D"], D_final=S["D_final"], switch_latency_s=S["lat"], sensor_lag_s=S["lag"],
                       decode_level=Dc.hold, decode_pct_of_max=pct(Dc.hold), decode_mhz=mhz(Dc.hold), decode_state=Dc.state(),
                       decode_pairs=Dc.pairs, decode_rejects=Dc.rejects, decode_abandons=Dc.abandons, decode_moves=Dc.s.moves,
                       decode_data=Dc.data, decode_search_log=Dc.s.log,
                       prefill_mode="separate" if pf_sep else ("separate_then_shared" if Fp.pairs else "shared"),
                       prefill_level=Fp.hold if (pf_sep or Fp.pairs) else None, prefill_pct_of_max=pct(Fp.hold) if (pf_sep or Fp.pairs) else None,
                       prefill_mhz=mhz(Fp.hold) if (pf_sep or Fp.pairs) else None, prefill_state=Fp.state(),
                       prefill_pairs=Fp.pairs, prefill_rejects=Fp.rejects, prefill_abandons=Fp.abandons, prefill_moves=Fp.s.moves,
                       prefill_data=Fp.data, prefill_search_log=Fp.s.log,
                       n_waves=len(waves), median_wave_s=st.median(waves) if waves else None,
                       sampling_s=round(S["samp_t"], 2), sampling_frac_gen=round(S["samp_t"] / gt, 4),
                       at100_frac=round(S["t100"] / tot, 4),
                       level_time_share={str(k): round(v / tot, 4) for k, v in sorted(S["level_time"].items())},
                       hook_msgs=hook.n, hook_missing=hook.last_seq - hook.n, energy_counter_total_j=round(e_all, 1) if e_all else None,
                       wall_s=round(time.monotonic() - t0, 2), lock_after_reset=gpu.locked, **gen)
        (out / "h7_summary.json").write_text(json.dumps(summary, indent=1, default=str))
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
