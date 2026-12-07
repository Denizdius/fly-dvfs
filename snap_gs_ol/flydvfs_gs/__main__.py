"""gs controller: GPOEO online golden-section search of the SM clock cap, one search per phase (prefill / decode).

usage: python -m flydvfs_gs --out DIR [--gpu 0] [--max-mhz 2430] [--shape NAME --memory FILE] -- application args...

Search: flydvfs_gs/golden.py = GPOEO's local search (Wang et al., IEEE TPDS 2022, DOI 10.1109/TPDS.2021.3137867;
github.com/ruixueqingyang/GPOEO @37d5a34, EPOpt/PyEPOpt.py L1263-1606, StateReward.py L15-21), objective EDP,
with one agreed reduction: R1 start at the 100 % gear (no XGBoost prediction). R2 (keep the best measured gear) was
replaced on Deniz's t426 decision by GPOEO's final smoothing (PyEPOpt.py L1613-1674): degree-3 fits of energy per token and
time per token over the measured gears, argmin of E x T over the integer gears between the lowest and highest measured gear.
Ours (fallbacks): < 4 measured gears or a bad fit -> best measured gear. Gears = the card's supported SM clocks (NVML, at the max memory clock) between 60 % and
100 % of the max clock; radius = int(0.10 x number of supported clocks of the card), as GPOEO.

Our guardrails (labelled ours, Deniz t420u):
- G1 per-phase search: a scheduler step is prefill when (total - decode)/total > 0.1 (h5 rule); a prefill wave lasts
  until no prefill step arrived for 0.3 s; during a wave the clock follows the prefill phase, otherwise the decode phase.
  Deniz Q9: the prefill phase follows the decode cap (no clock change at wave edges, prefill steps not measured)
  until the median of >= 3 completed prefill waves lasts > 1 s; from then on it has its own search, trials and cap.
- G2 settle: steps that start less than 0.3 s after a clock change are not measured.
- G3 trial: whole detected load periods of the phase's own steps at the trial gear, at least 5 s (pauses while the other phase owns the
  clock). The period comes from FFT peaks of the phase's running count (periods 0.5..15 s, adjacent-sub-curve error, +-10 %
  refinement); GPOEO does the same on its power/instruction traces (PyEPOpt.py L791-843, window = last 2 periods or a fixed 4 s) -
  the running count as the period source is OURS. At 5 s of trial time the period is looked up; the trial then ends after
  ceil(5 s / T) x T of own time. No period < 15 s found: fixed 5 s. score = EDP per token = (J/token) x (s/token); decode tokens =
  all scheduled tokens of decode steps, prefill tokens = prefill tokens (h5/h7 units). NVML energy counter (100 ms, interpolated).
- G4 (REMOVED, Deniz t426): no trial is discarded for load changes inside it; the min/max running count of a trial is only logged.
- G5 re-search only on POWER drift (Deniz t438u/t440u): while a phase holds its cap, 5 s windows of its own steps give power at
  the cap; GPOEO's min/max fluctuation (max - min)/mean (PyEPOpt.py L645-693) of power above DRIFT_THR starts a new search:
  fluctuation < 0.5 -> local restart, >= 0.5 -> full restart (GPOEO L700-711). tokens/s and running count are logged, not used.
  Local restart starts its search at the held cap (GPOEO L700-701: PredictedOptGear = SearchedOptGear), so the cap stays applied
  while the restart searches. Full restart: GPOEO redoes its XGBoost prediction; there is none here (R1), so it starts at 100 %.
- Q7 (cross-trial running-count rule) is DISABLED (Deniz t438u/t440u, part of "power only"): no restart on running-count changes.
- Summary (fix 1, Deniz t438u): if a restart is still searching when the workload ends, the reported cap of the phase is the result
  of its last finished search, and restart_unfinished = true ("restart unfinished").
- G6 very short runs: with --memory, a shape whose previous run had a generation window < SHORT_RUN_S holds the caps
  stored for it (no search). Every run stores its best measured caps for the next run of the shape.
- G7 capping starts at the first hook step; model load and warm-up stay at 100 % (unlocked).
Caps are logged in MHz and in % of the max clock (--max-mhz, default NVML max). 100 % = unlocked (clocks reset).
Logs: steps.csv, nvml.csv, gs_decisions.csv, gs_summary.json (every trial, every search event, state)."""
from __future__ import annotations
import argparse, bisect, csv, json, math, os, signal, socket, statistics as st, struct, subprocess, sys, tempfile, threading, time
from pathlib import Path
import numpy as np
import pynvml as N
from .golden import Search, radius_for
from .onlineload import factors as online_factors
from .decstart import DecodeClock, needs_own_clock, prefill_share

# ---- constants (written here on purpose; no environment or config indirection) ----
TICK = 0.025            # controller loop period (s), as h7
RATIO_THR = 0.1         # G1 prefill step: prefill share of scheduled tokens > 0.1 (h5 rule)
WAVE_GAP = 0.3          # G1 prefill wave ends 0.3 s after the last prefill step (h5 / PO rule)
SETTLE_S = 0.3          # G2 not measured for 0.3 s after each clock change
TRIAL_S = 5.0           # G3 measured seconds per trial
PERIOD_MAX_S = 15.0     # G3 (ours): longest load period looked for in the running count (GPOEO Algorithm 1 style); none found -> fixed TRIAL_S
PERIOD_MIN_S = 0.5      # G3 (ours): shortest period candidate
PERIOD_HIST_S = 90.0    # G3 (ours): seconds of the phase's own steps kept for the period detection
PERIOD_FS = 10.0        # G3 (ours): the running count is resampled at 10 Hz on the phase's own time axis
FLOOR_PCT = 60.0        # agreed search range 60..100 % of max
DRIFT_WINDOW_S = 5.0    # G5 monitoring window (s of the phase's own steps)
DRIFT_THR = 0.30        # G5: GPOEO PowerError for a non-periodic state (PyEPOpt.py L520); power fluctuation above it -> restart.
                        # Deniz t438u/t440u: the drift monitor watches POWER ONLY, as GPOEO (PyEPOpt.py L693); the running-count and tokens/s legs are removed.
FULL_RESTART = 0.5      # G5 GPOEO ReFullMeasureThreshold (PyEPOpt.py L522): power fluctuation >= 0.5 -> full restart, below it (but > DRIFT_THR) -> local restart
SHORT_RUN_S = 60.0      # G6 (Q8 approved): a shape is "very short" when its previous generation window was < 60 s
FOLLOW_MAX_S = 3.0      # switch-follow latency is logged up to 3 s (log only, no control use)
PF_WAVE_MIN_S = 1.0     # Deniz Q9: prefill gets its own search only when the median prefill wave lasts > 1 s
PF_MIN_WAVES = 3        # Q9 detail (ours): the median is taken over >= 3 completed waves
# ---- switchable variants (Deniz t450u: "Test all three fixes"); default v3 = no variant ----
#   f1  extra walk probe: when the downward walk says "not better than pred", one more walk step a full radius further down
#   f2  trial score = EDP per scheduler step (E/steps x t/steps), as h5 decode, instead of EDP per token
#   f3  initial searches start at the gear nearest 0.90 x sustained clock (h5 prior), instead of the top gear (R1)
#   f12 = f1 + f2
#   f13  = f1 + f3 (start at 0.90 x sustained, one extra downward walk step)
#   f135 = f13 + upward probe (code review #5, ours): after the start trial, one trial a radius higher (capped at 100 %); if it
#          is better (compute-bound load) the walk goes up while better, else that gear tops the bracket. Applies to initial
#          searches and local restarts. f135 also turns on code review #6 (relative period refinement grid) and #7 (settle
#          check against the switch in force at the step). Deniz approved building and testing it offline, 2026-12-05.
#   f135a = f135 + adaptive decode trial length (Deniz, 2026-12-05): a decode trial closes as soon as it has >= TRIAL_MIN_S
#          (10 NVML energy samples), >= ADAPT_MIN_STEPS steps and a standard error of the mean step time <= ADAPT_SE; else it
#          runs to TRIAL_S as before (so a search is never slower than f135). Prefill trials keep the fixed / whole-wave window.
#   f13all = f135 + code review #3 noise floor (walk stops only when the lower gear is > NOISE_TIE worse; the upward probe moves
#          only when > NOISE_TIE better) + #4 drift monitor reset (min/max over the last DRIFT_KEEP windows only, and windows
#          with the running count < DRIFT_LOAD_MIN x the hold's first window are not used, so a draining batch is no drift)
#   f135s = f135 + sustained ceiling (fix 4, Deniz 2026-12-06): after fix 3 measures the sustained clock at 100 %, the gear grid
#          keeps only clocks below it plus 100 % (unlocked). A lock above the clock the card holds under load does nothing, so
#          those gears only added noise trials and let the upward probe stall above the real clock (diag_f135, apl18/des02).
#   f135b = f135a + sustained ceiling + stricter adaptive stop (fix 5, Deniz 2026-12-06): an adaptive decode trial also needs
#          >= ADAPT_MIN_TOK tokens and a steady running count (CV of the running count <= ADAPT_RUN_CV); else the trial runs
#          to TRIAL_S / whole periods as in f135. 1 s trials whose running count drifted gave load-biased scores (diag_f135).
#   off   = measurement only (des02 o2000 rerun, 2026-12-06): hook, energy and generation window as every variant, but the clock
#          is never locked (both phases held at 100 %) and the short-run memory is not written. The uncapped arm of a rerun.
#   selected by --variant or by the environment variable GS_VARIANT (CLI wins); "" / v3 = v3 behaviour unchanged
START_PRIOR = 0.90          # fix 3: fraction of the sustained clock (h5 prior, h5 __main__.py P["prior"])
SUSTAINED_MEASURE_S = 1.5   # fix 3: sustained clock measured for 1.5 s after the first hook step (h5 measure_s)
SUSTAINED_MIN_N = 10       # f3ol decode start: clock samples needed (same as fix 3)
SUSTAINED_MAX_S = 30.0     # f3ol decode start: longest wait for them after the first step (same as fix 3)
SUSTAINED_UTIL = 60         # fix 3: busy samples = GPU util >= 60 % (h5)
NOISE_TIE = 0.03            # f13all (#3): tie band, about the 5 s trial noise seen on des02/apl21 (fixed, ours)
DRIFT_KEEP = 6              # f13all (#4): drift min/max over the last 6 monitor windows (30 s)
DRIFT_LOAD_MIN = 0.5        # f13all (#4): skip windows whose running count fell below half of the first hold window
TRIAL_MIN_S = 1.0           # f135a: shortest decode trial (the NVML energy counter is sampled every 0.1 s -> >= 10 samples)
ADAPT_MIN_STEPS = 30        # f135a: at least 30 decode steps per trial
ADAPT_SE = 0.01             # f135a: close when the standard error of the mean step time is <= 1 % of the mean
ADAPT_MIN_TOK = 5000        # f135b: an adaptive decode trial needs >= 5000 tokens
ADAPT_RUN_CV = 0.02         # f135b: and a running count whose coefficient of variation inside the trial is <= 2 %
VARIANTS = ("v3", "f1", "f2", "f3", "f12", "f13", "f135", "f13all", "f135a", "f135s", "f135b", "off", "f3lc", "f3ol")   # f3lc: snap_gs_lc and here; f3ol: only in snap_gs_ol
FMT = struct.Struct("<dQIIIQII")
HOOK_DIR = str(Path(__file__).resolve().parent / "hook")


def detect_period(t_axis, x, relative_grid=False):
    """Load period of the running count (ours; the idea is GPOEO's period detection, Algorithm 1 / PyEPOpt.py L791-843, applied to
    the running count instead of the power trace). t_axis: seconds on the phase's own time axis (increasing); x: values.
    FFT peaks >= 0.6 of the largest peak with periods in [PERIOD_MIN_S, PERIOD_MAX_S]; the candidate whose adjacent sub-curves
    differ least (mean relative difference, needs >= 3 whole sub-curves) wins, refined +-10 %. Returns (T, err) or (None, None).
    Same logic as gate_replay.period used in the replay of Deniz's t426 decision."""
    t_axis = np.asarray(t_axis, float); x = np.asarray(x, float)
    if len(t_axis) < 4 or t_axis[-1] - t_axis[0] < 4.0:
        return None, None
    grid = np.arange(t_axis[0], t_axis[-1], 1.0 / PERIOD_FS)
    raw = np.interp(grid, t_axis, x)
    if len(raw) < 40:
        return None, None
    y = raw - raw.mean()
    Y = np.abs(np.fft.rfft(y)); f = np.fft.rfftfreq(len(y), 1.0 / PERIOD_FS)
    pk = [i for i in range(1, len(Y) - 1) if Y[i] > Y[i - 1] and Y[i] >= Y[i + 1] and PERIOD_MIN_S <= 1.0 / f[i] <= PERIOD_MAX_S]
    if not pk:
        return None, None
    m = max(Y[i] for i in pk)
    cands = [1.0 / f[i] for i in pk if Y[i] >= 0.6 * m]

    def err(T):
        L = int(round(T * PERIOD_FS)); n = len(raw) // L if L else 0
        if n < 3 or L < 3:
            return 9.0
        subs = [raw[i * L:(i + 1) * L] for i in range(n)]
        return float(np.mean([np.mean(np.abs(subs[i] - subs[i + 1]) / np.maximum((np.abs(subs[i]) + np.abs(subs[i + 1])) / 2, 1e-9)) for i in range(n - 1)]))
    best = min(cands, key=err)
    if err(best) >= 9.0:
        return None, None
    if relative_grid:   # code review #6 (f135): 21 relative steps over +-10 % plus the candidate; ties go to the one closest to best
        T = min([best] + list(np.linspace(best * 0.9, best * 1.1, 21)), key=lambda c: (round(err(c), 12), abs(c - best)))
    else:               # v3: absolute 0.1 s grid (skips best, biases short periods, e.g. 0.6 s -> 0.64 s)
        T = min(np.arange(best * 0.9, best * 1.1 + 1e-9, 0.1), key=err)
    T = min(max(float(T), PERIOD_MIN_S), PERIOD_MAX_S)   # the +-10 % refinement stays inside [PERIOD_MIN_S, PERIOD_MAX_S] (Deniz t440u, fix 6)
    return T, err(T)


def run_cv(acc):
    """f135b: coefficient of variation of the running count over the steps of a trial accumulator (rsum, r2, n)."""
    n = acc["n"]
    if n <= 0 or acc["rsum"] <= 0:
        return float("inf")
    m = acc["rsum"] / n
    return math.sqrt(max(acc.get("r2", 0.0) / n - m * m, 0.0)) / m


def code_provenance():
    """Which controller code ran (review #1): repo commit (+dirty) passed by the launcher, the package path, and a sha256 over
    the package's .py files, so two runs of one campaign can be checked for identical code."""
    import hashlib
    pkg = Path(__file__).resolve().parent
    h = hashlib.sha256()
    for f in sorted(pkg.rglob("*.py")):
        h.update(str(f.relative_to(pkg)).encode()); h.update(f.read_bytes())
    return dict(repo_commit=os.environ.get("GS_REPO_COMMIT") or None, package=str(pkg), sha256_py=h.hexdigest())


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
        """Unlock the SM clock. A failure is printed and kept in reset_error (review #8), not swallowed."""
        self.reset_error = None
        try:
            with self.lock:
                N.nvmlDeviceResetGpuLockedClocks(self.h)
            self.locked = None
        except N.NVMLError as e:
            self.reset_error = str(e)
            print(f"[gs] clock reset failed: {e}", file=sys.stderr, flush=True)

    def applied_clocks(self):
        """Read-back after a reset: current SM clock and the max SM clock NVML reports (review #8)."""
        try:
            with self.lock:
                return dict(sm_mhz=N.nvmlDeviceGetClockInfo(self.h, N.NVML_CLOCK_SM),
                            sm_max_mhz=N.nvmlDeviceGetMaxClockInfo(self.h, N.NVML_CLOCK_SM), reset_error=self.reset_error)
        except N.NVMLError as e:
            return dict(read_error=str(e), reset_error=self.reset_error)

    def close(self):
        self.stop.set()
        self.th.join(timeout=2)
        self.f.close()


class Phase:
    def __init__(self, name, is_pf):
        self.name = name; self.is_pf = is_pf
        self.mode = "idle"          # idle | search | hold | reuse
        self.search = None; self.search_info = None; self.searches = []
        self.trial = None           # accumulator of the running trial
        self.held = None            # held gear index
        self.reward_default = None  # EDP/token of the last 100 % trial (logged; would be the 0.75-rule denominator if enabled)
        self.trials = []            # every trial (accepted and discarded)
        self.mon = None; self.dq = {}; self.monitor = []
        self.ph_time = 0.0
        self.rs_t = []; self.rs_x = []   # the phase's own steps: end time on its own time axis, running count (period detection)

    def new_trial(self, gear):
        self.trial = dict(gear=gear, dt=0.0, tok=0, E=0.0, n=0, rmin=None, rmax=None, rsum=0.0, t0=None, T=None, T_err=None, target=TRIAL_S, win="fixed", looked=False, s1=0.0, s2=0.0)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--gpu", type=int, default=0)
    ap.add_argument("--max-mhz", type=int, default=None, help="cap reference = card MAX SM clock (default NVML max)")
    ap.add_argument("--shape", default=None, help="shape name for the short-run memory (G6)")
    ap.add_argument("--memory", type=Path, default=None, help="JSON file with the caps of earlier runs per shape (G6)")
    ap.add_argument("--variant", default=None, choices=VARIANTS, help="switchable fix variant (default: GS_VARIANT or v3)")
    ap.add_argument("--lc-coef", type=Path, default=Path(__file__).resolve().parent / "lc_coef_des02_2B.json", help="f3lc: coefficient file")
    ap.add_argument("command", nargs=argparse.REMAINDER)
    a = ap.parse_args(argv)
    variant = (a.variant or os.environ.get("GS_VARIANT") or "v3").strip().lower()
    if variant in ("", "0", "none", "default"):
        variant = "v3"
    if variant not in VARIANTS:
        print(f"[gs] unknown variant {variant!r}; allowed: {VARIANTS}", file=sys.stderr); return 2
    FIX1 = variant in ("f1", "f12", "f13", "f135", "f13all", "f135a", "f135s", "f135b")
    FIX2 = variant in ("f2", "f12")
    FIX3 = variant in ("f3", "f13", "f135", "f13all", "f135a", "f135s", "f135b", "f3lc", "f3ol")
    OL = variant == "f3ol"                        # f3ol = f3 + decode trial scores corrected for load, learned from this search only (onlineload.py)
    LC = None                                     # f3lc = f3 + decode trial scores corrected for running requests and total context (loadcorr.py)
    UP_PROBE = variant in ("f135", "f13all", "f135a", "f135s", "f135b")      # code review #5: upward probe
    REVIEW67 = variant in ("f135", "f13all", "f135a", "f135s", "f135b")      # code review #6 (period grid) and #7 (settle check per step)
    ADAPT = variant in ("f135a", "f135b")         # adaptive decode trial length
    CEIL_SUST = variant in ("f135s", "f135b")     # fix 4: no gears at or above the sustained clock except 100 %
    ADAPT_STRICT = variant == "f135b"             # fix 5: adaptive stop also needs enough tokens and a steady running count
    NOISE = variant == "f13all"                   # code review #3: noise floor
    DRIFT_FIX = variant == "f13all"               # code review #4: drift monitor window + load gate
    cmd = a.command[1:] if a.command[:1] == ["--"] else list(a.command)   # only the leading separator (review #14)
    out = a.out
    if variant == "f3lc":     # fail before the benchmark starts when there is no correction for this shape
        from .loadcorr import LoadCorr
        try:
            LC = LoadCorr(a.lc_coef, a.shape or "")
        except Exception as exc:
            print(f"[gs] f3lc: no load correction for shape {a.shape!r}: {exc!r}", file=sys.stderr); return 2
    out.mkdir(parents=True, exist_ok=True)
    tmp = tempfile.mkdtemp(prefix="gs-")
    sock = os.path.join(tmp, "hook.sock")
    gpu = Gpu(a.gpu, out)
    gpu.reset()
    REF = a.max_mhz or gpu.sm_max
    # ---- gear grid: GPOEO gears = every supported SM clock (paper 5.1.1; PowerManager.cpp L23-25, L89) ----
    card = [c for c in gpu.supported if c <= REF]
    if not card:   # review #15: never invent clocks (master's rule); fail instead of a made-up 15 MHz grid
        print("[gs] NVML lists no supported SM clocks <= the reference; refusing to invent a gear grid", file=sys.stderr)
        gpu.close(); return 2
    n_card = len(card)
    gears = [c for c in card if c >= FLOOR_PCT / 100 * REF - 1e-9 and c < REF] + [REF]   # last gear = 100 % (unlocked)
    TOP = len(gears) - 1
    RADIUS = radius_for(n_card)
    pct = lambda g: round(100.0 * gears[g] / REF, 2)
    mhz = lambda g: gears[g]
    S = dict(gear=TOP, hist=[(0.0, TOP)], switches=0, last_switch=-1e9, first_step_t=-1e9, follow=None, follow_s=[], gear_time={}, t_first=None)

    def gear_at(t):
        h = S["hist"]
        for i in range(len(h) - 1, -1, -1):
            if h[i][0] <= t:
                return h[i][1]
        return TOP

    def settled(t, dt):
        """G2 per step (code review #7, f135): the switch in force at t is >= SETTLE_S old and no switch happens inside [t, t + dt].
        (v3 checks the LATEST switch, so a switch made after t, e.g. at a prefill wave, drops valid steps.)"""
        h = S["hist"]
        i = bisect.bisect_right([x[0] for x in h], t) - 1
        t_sw = max(h[i][0] if i >= 0 else -1e9, S["first_step_t"])
        return t - t_sw >= SETTLE_S and not (i + 1 < len(h) and h[i + 1][0] <= t + dt)
    hook = Hook(sock, out, lambda t: pct(gear_at(t)))
    log = open(out / "gs_decisions.csv", "w", newline="")
    lw = csv.writer(log)
    lw.writerow(["t", "t_rel", "phase", "event", "gear", "mhz", "pct_of_max", "detail"])
    t0 = time.monotonic()

    def dlog(phase, event, gear=None, detail=""):
        t = time.monotonic()
        lw.writerow([f"{t:.4f}", f"{t - t0:.3f}", phase, event, "" if gear is None else gear,
                     "" if gear is None else mhz(gear), "" if gear is None else pct(gear), detail])
        log.flush()

    def apply(g, why):
        now = time.monotonic()
        if g == S["gear"]:
            return False
        frm = gpu.sm()
        gpu.set_lock(None if g == TOP else mhz(g))
        prev = S["gear"]
        S["gear"] = g; S["last_switch"] = now; S["switches"] += 1
        S["hist"].append((now, g))
        S["follow"] = dict(t=now, target=mhz(g), frm=frm)
        dlog("ctl", "switch", g, f"{pct(prev)}% ({mhz(prev)} MHz) -> {pct(g)}% ({'unlocked' if g == TOP else str(mhz(g)) + ' MHz'}) {why}")
        return True

    def watch_follow(now):
        f = S["follow"]
        if f is None:
            return
        c = gpu.sm()
        ok = abs(c - f["target"]) <= 30 if f["target"] < f["frm"] else c >= f["frm"] + 0.6 * (f["target"] - f["frm"])
        if ok or now - f["t"] > FOLLOW_MAX_S:
            S["follow_s"].append(round(now - f["t"], 3) if ok else None); S["follow"] = None

    # ---- G6 memory ----
    memory = {}
    if a.memory and a.memory.exists():
        try:
            memory = json.loads(a.memory.read_text())
        except Exception:
            memory = {}
    prev = memory.get(a.shape) if a.shape else None
    # reuse only when the stored entry holds a cap (the first version logged "reuse" for entries without caps and then searched)
    reuse = bool(prev and prev.get("gen_window_s") is not None and prev["gen_window_s"] < SHORT_RUN_S
                 and prev.get("max_ref_mhz") == REF and (prev.get("decode_mhz") or prev.get("prefill_mhz")))

    def nearest_gear(m):
        return min(range(len(gears)), key=lambda i: abs(gears[i] - m))

    Dc = Phase("decode", False); Fp = Phase("prefill", True)

    def start_search(C, kind, start, now, why=""):
        dflt = None    # Deniz Q1: GPOEO's 0.75 rule (PyEPOpt.py L1489) is inactive (see golden.LOW_STOP)
        C.search = Search(start=start, floor=0, radius=RADIUS, reward_default=dflt, extra_probe=1 if FIX1 else 0,
                          ceil=TOP if UP_PROBE else None, tie=NOISE_TIE if NOISE else 0.0)
        C.mode = "search"; C.trial = None; C.mon = None; C.dq = {}
        C.search_info = dict(id=len(C.searches) + 1, kind=kind, why=why, start_gear=start, start_mhz=mhz(start), start_pct=pct(start),
                             radius_gears=RADIUS, t_start=round(now - t0, 3), reward_default_given=dflt)
        C.searches.append(C.search_info)
        dlog(C.name, "search_start", start, f"{kind} radius {RADIUS} gears {why}")

    def finish_search(C, now):
        g = C.search.result
        info = C.search_info
        info.update(t_end=round(now - t0, 3), duration_s=round(now - t0 - info["t_start"], 3), result_gear=g, result_mhz=mhz(g),
                    result_pct=pct(g), n_measured=len(C.search.R), reward_default_used=C.search.reward_default,
                    measured={str(k): dict(mhz=mhz(k), pct=pct(k), edp_per_tok=v) for k, v in sorted(C.search.R.items())},
                    events=[list(e) for e in C.search.log])
        C.held = g; C.mode = "hold"; C.search = None; C.trial = None
        C.mon = None; C.dq = {}
        dlog(C.name, "search_end", g, f"best measured of {info['n_measured']} gears after {info['duration_s']} s")

    def want(C):
        if C.mode == "follow":
            return START if own is not None else want(Dc)     # f3ol: prefill keeps f3's start cap while decode measures its own clock
        if C.mode == "search":
            g = C.search.want()
            return TOP if g is None else g
        if C.mode in ("hold", "reuse"):
            return C.held
        return TOP

    OFF = variant == "off"
    if OFF:
        for C in (Dc, Fp):
            C.held = TOP; C.mode = "reuse"
    elif reuse:
        for C, key in ((Dc, "decode_mhz"), (Fp, "prefill_mhz")):
            m = prev.get(key) or prev.get("decode_mhz")
            if m:
                C.held = nearest_gear(m); C.mode = "reuse"

    stop = {"sig": False}

    def on_term(*_):
        stop["sig"] = True
    signal.signal(signal.SIGTERM, on_term)
    env = os.environ.copy()
    env["FLYDVFS_HOOK_SOCK"] = sock
    env["PYTHONPATH"] = HOOK_DIR + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    proc = None
    rc = 1
    summary = dict(controller="gs", variant=variant, method="GPOEO online local search (golden section), objective EDP per token",
                   source=dict(paper="Wang et al., Dynamic GPU Energy Optimization for Machine Learning Training Workloads, IEEE TPDS 2022",
                               doi="10.1109/TPDS.2021.3137867", code="github.com/ruixueqingyang/GPOEO@37d5a340ca30",
                               reductions=["R1 start at 100 % (no XGBoost start)"], smoothing="degree-3 fit of energy and time per token over the measured gears, argmin of E*T (PyEPOpt.py L1613-1674); fallbacks ours"),
                   constants=dict(TICK=TICK, RATIO_THR=RATIO_THR, WAVE_GAP=WAVE_GAP, SETTLE_S=SETTLE_S, TRIAL_S=TRIAL_S,
                                  PERIOD_MIN_S=PERIOD_MIN_S, PERIOD_MAX_S=PERIOD_MAX_S, PERIOD_HIST_S=PERIOD_HIST_S,
                                  FLOOR_PCT=FLOOR_PCT, DRIFT_WINDOW_S=DRIFT_WINDOW_S, DRIFT_THR=DRIFT_THR, FULL_RESTART=FULL_RESTART,
                                  SHORT_RUN_S=SHORT_RUN_S, drift_monitor="power only (GPOEO L693); running-count and tokens/s legs and Q7 disabled (Deniz t438u/t440u)",
                                  PF_WAVE_MIN_S=PF_WAVE_MIN_S, PF_MIN_WAVES=PF_MIN_WAVES,
                                  ADAPT_SE=ADAPT_SE, ADAPT_MIN_STEPS=ADAPT_MIN_STEPS, ADAPT_MIN_TOK=ADAPT_MIN_TOK, ADAPT_RUN_CV=ADAPT_RUN_CV,
                                  restart_start="local: held cap (GPOEO L700-701); full: 100 % (GPOEO re-predicts, no XGBoost here = R1)"),
                   gpu=N.nvmlDeviceGetName(gpu.h), sm_max_nvml=gpu.sm_max, max_ref_mhz=REF, n_card_gears=n_card,
                   radius_gears=RADIUS, gears_mhz=gears, gears_pct=[pct(i) for i in range(len(gears))],
                   power_limit_w=N.nvmlDeviceGetEnforcedPowerLimit(gpu.h) / 1000, command=cmd, shape=a.shape,
                   memory_file=str(a.memory) if a.memory else None, memory_entry=prev, reuse=reuse,
                   code=code_provenance(), kv_cache_bytes_pinned=os.environ.get("GS_KV_CACHE_BYTES") or None,
                   load_corr=dict(file=str(a.lc_coef), source=LC.source, e=LC.e, t=LC.t) if LC is not None else None, online_load_corr=OL)
    tg0 = time.monotonic()
    waves = []
    try:
        proc = subprocess.Popen(cmd, env=env)
        while proc.poll() is None and hook.first_t is None and not stop["sig"]:
            time.sleep(0.05)
        tg0 = time.monotonic()
        summary["first_step_after_launch_s"] = round(tg0 - t0, 2)
        dlog("ctl", "first_step", None, "hook active; capping starts" + (" (reuse of stored caps)" if reuse else ""))
        START = TOP
        own = None                      # f3ol: decode measures its own clock first (decstart.py); None = f3's start
        if FIX3:
            # fix 3 (h5 start): sustained clock at 100 % from busy samples for 1.5 s after the first step, then start at 0.90 x sustained
            sustained = None
            while proc.poll() is None and not stop["sig"]:
                time.sleep(0.1)
                with gpu.lock:
                    busy = [r[2] for r in gpu.rows if r[0] >= tg0 and r[3] >= SUSTAINED_UTIL]
                if time.monotonic() - tg0 >= SUSTAINED_MEASURE_S and len(busy) >= 10:
                    sustained = int(st.median(busy)); break
                if time.monotonic() - tg0 > 30:
                    break
            sustained = sustained or gpu.sm_max
            if CEIL_SUST and sustained < REF:
                # fix 4: gears at or above the sustained clock lock nothing the card does not already do; drop them (100 % stays)
                old_n = len(gears)
                gears[:] = [c for c in gears[:-1] if c < sustained] + [REF]
                TOP = len(gears) - 1
                S["gear"] = TOP; S["hist"] = [(0.0, TOP)]
                summary.update(gears_mhz=list(gears), gears_pct=[pct(i) for i in range(len(gears))], sustained_ceiling=True,
                               gears_dropped=old_n - len(gears))
                dlog("ctl", "ceiling", TOP, f"fix 4: {old_n - len(gears)} gears >= sustained {sustained} MHz dropped; top below 100 % = "
                     f"{gears[-2] if len(gears) > 1 else None} MHz")
            START = nearest_gear(START_PRIOR * sustained)
            summary.update(sustained_mhz=sustained, start_target_mhz=round(START_PRIOR * sustained, 1), start_gear=START, start_pct=pct(START))
            dlog("ctl", "sustained", START, f"fix 3: sustained {sustained} MHz, start gear {pct(START)} % ({mhz(START)} MHz) = nearest to {START_PRIOR} x sustained")
            if OL and not reuse:
                with gpu.lock:
                    tb = [r[0] for r in gpu.rows if r[0] >= tg0 and r[3] >= SUSTAINED_UTIL]
                with hook.lock:
                    sp = [(x[0], x[2] > 0 and (x[2] - x[3]) / x[2] > RATIO_THR) for x in hook.steps]
                share = prefill_share(sp, tb); ref_start = nearest_gear(START_PRIOR * REF)
                if needs_own_clock(share, START, ref_start, RADIUS):
                    own = DecodeClock(SUSTAINED_MEASURE_S, SUSTAINED_MIN_N, SETTLE_S)
                    dlog("ctl", "decode_start_wait", None, f"{share:.2f} of the window is prefill and the start may be {ref_start - START} gears too low "
                         f"(> radius {RADIUS}): decode stays uncapped until its own clock is measured")
                summary.update(window_prefill_share=round(share, 3), decode_start_own=own is not None)
        S["last_switch"] = tg0          # G2/G7: the first 0.3 s after the first step are not measured
        S["first_step_t"] = tg0
        idx = 0
        wave_on = False; wave_t0 = 0.0; last_pf_t = -1e9
        last_tick = time.monotonic()

        def owner():
            return Fp if wave_on else Dc
        last_pf_end = -1e9

        def close_trial(C, t_end):
            tr = C.trial; C.trial = None
            g = tr["gear"]
            row = dict(t_rel=round(t_end - t0, 3), phase=C.name, search_id=C.search_info["id"] if C.search_info else None,
                       gear=g, mhz=mhz(g), pct=pct(g), dt_s=round(tr["dt"], 4), energy_j=round(tr["E"], 3), tokens=tr["tok"],
                       steps=tr["n"], running_min=tr["rmin"], running_max=tr["rmax"], window=tr["win"], period_s=tr["T"], period_err=tr["T_err"],
                       running_mean=round(tr["rsum"] / max(tr["n"], 1), 2), wall_s=round(t_end - tr["t0"], 3))
            jpt = tr["E"] / tr["tok"]; spt = tr["dt"] / tr["tok"]
            row.update(j_per_tok=jpt, s_per_tok=spt, edp_per_tok=jpt * spt, accepted=True, reason="")   # G4 (discard on min/max inside the trial) removed, Deniz t426
            if FIX2 and tr["n"] > 0:     # fix 2: EDP per scheduler step
                js = tr["E"] / tr["n"]; ss = tr["dt"] / tr["n"]
                row.update(j_per_step=js, s_per_step=ss, edp_per_step=js * ss)
                score, e_fit, t_fit = js * ss, js, ss
            else:
                score, e_fit, t_fit = jpt * spt, jpt, spt
            if LC is not None and not C.is_pf:   # f3lc: move the trial to the load of this search's first trial
                load = (tr["rsum"] / max(tr["n"], 1), tr.get("csum", 0.0) / max(tr["n"], 1))
                ref = C.search_info.setdefault("lc_ref", list(load))
                fe, ft = LC.factors(*load, ref)
                e_fit, t_fit = e_fit * fe, t_fit * ft
                score = e_fit * t_fit
                row.update(ctx_mean=round(load[1], 1), lc_fe=fe, lc_ft=ft, edp_per_tok_lc=score)
            if OL and not C.is_pf:               # f3ol: refit on all trials of this search, update the earlier scores, then report this one
                hist = C.search_info.setdefault("ol_trials", [])
                hist.append([g, jpt, spt, tr["rsum"] / max(tr["n"], 1), tr.get("csum", 0.0) / max(tr["n"], 1)])
                F = online_factors(hist, RADIUS)
                for h, (fe, ft) in zip(hist[:-1], F):
                    if h[0] != g:
                        C.search.ET[h[0]] = (h[1] * fe, h[2] * ft); C.search.R[h[0]] = h[1] * fe * h[2] * ft
                fe, ft = F[-1]
                e_fit, t_fit = jpt * fe, spt * ft
                score = e_fit * t_fit
                C.search_info["ol_factors"] = [list(f) for f in F]
                row.update(ctx_mean=round(hist[-1][4], 1), ol_fe=fe, ol_ft=ft, edp_per_tok_ol=score)
            C.trials.append(row)
            if g == TOP:
                C.reward_default = score
            unit = "step" if (FIX2 and tr["n"] > 0) else "token"
            dlog(C.name, "trial", g, f"EDP/{unit} {score:.6g} (J/tok {row['j_per_tok']:.5g}, s/tok {row['s_per_tok']:.5g}, {tr['tok']} tok, {tr['n']} steps, run {row['running_mean']} [{tr['rmin']}..{tr['rmax']}], window {tr['dt']:.2f} s {tr['win']})" + (f" raw {row['edp_per_tok']:.6g} ctx {row['ctx_mean']:.0f}" if "ctx_mean" in row else ""))
            C.search.report(g, score, e_fit, t_fit)
            if C.search.done:
                finish_search(C, t_end)

        def monitor(C, t_end):
            m = C.mon; C.mon = None
            vals = dict(power_w=m["E"] / m["dt"], tok_per_s=m["tok"] / m["dt"], running=m["rsum"] / max(m["n"], 1))
            fl = {}
            if DRIFT_FIX:   # code review #4: sliding min/max over the last DRIFT_KEEP windows; a draining batch is not drift
                C.dq.setdefault("_run0", vals["running"])
                if vals["running"] < DRIFT_LOAD_MIN * C.dq["_run0"]:
                    C.monitor.append(dict(t_rel=round(t_end - t0, 3), gear=C.held, skipped="draining", **{k: round(v, 4) for k, v in vals.items()}))
                    return
                hist = C.dq.setdefault("_hist", []); hist.append(vals); del hist[:-DRIFT_KEEP]
                for k in vals:
                    lo, hi = min(h[k] for h in hist), max(h[k] for h in hist)
                    mean = (lo + hi) / 2
                    fl[k] = abs(hi - lo) / mean if mean > 0 else 0.0
            for k, v in vals.items():
                if DRIFT_FIX:
                    break
                lo, hi = C.dq.get(k, (v, v))
                lo, hi = min(lo, v), max(hi, v); C.dq[k] = (lo, hi)
                mean = (lo + hi) / 2
                fl[k] = abs(hi - lo) / mean if mean > 0 else 0.0
            C.monitor.append(dict(t_rel=round(t_end - t0, 3), gear=C.held, **{k: round(v, 4) for k, v in vals.items()},
                                  **{"fluct_" + k: round(v, 4) for k, v in fl.items()}))
            # Deniz t438u/t440u: power only, as GPOEO (PyEPOpt.py L693). tokens/s and running count are logged above, not used.
            if fl["power_w"] > DRIFT_THR:
                if fl["power_w"] < FULL_RESTART:          # GPOEO L700-701: local restart, pred = last searched (held) gear
                    start = C.held if C.held is not None else TOP
                    start_search(C, "local_restart", start, t_end, f"power fluctuation {fl['power_w']:.3f} > {DRIFT_THR} (GPOEO kind: local; start at the held cap {pct(start)} %)")
                else:                                     # GPOEO L706-711: full restart, prediction redone; no XGBoost here -> 100 % (R1)
                    start_search(C, "full_restart", TOP, t_end, f"power fluctuation {fl['power_w']:.3f} >= {FULL_RESTART} (GPOEO kind: full; start at 100 %)")

        while proc.poll() is None and not stop["sig"]:
            time.sleep(TICK)
            now = time.monotonic()
            el = now - last_tick; last_tick = now
            S["gear_time"][S["gear"]] = S["gear_time"].get(S["gear"], 0.0) + el
            watch_follow(now)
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
                is_pf = tot > 0 and (tot - dec) / tot > RATIO_THR
                if is_pf:
                    if not wave_on:
                        wave_on = True; wave_t0 = t
                    last_pf_t = t
                    if 0 < dt < 2.0:
                        last_pf_end = t + dt
                elif wave_on and (t - last_pf_t) >= WAVE_GAP:
                    wave_on = False; waves.append(round(max(last_pf_end, last_pf_t) - wave_t0, 3))
                    if Fp.mode == "follow" and len(waves) >= PF_MIN_WAVES and st.median(waves) > PF_WAVE_MIN_S:
                        start_search(Fp, "initial", START, t, f"median prefill wave {st.median(waves):.2f} s > {PF_WAVE_MIN_S} s over {len(waves)} waves (Q9)")
                if own is not None:
                    with gpu.lock:
                        i0 = bisect.bisect_left(gpu.rows, (t,)); i1 = bisect.bisect_left(gpu.rows, (t + dt,))
                        clks = [r[2] for r in gpu.rows[i0:i1] if r[3] >= SUSTAINED_UTIL]
                    if is_pf or (0 < dt < 2.0 and gear_at(t) == TOP and settled(t, dt)):     # decode counts only uncapped and >= SETTLE_S after a switch
                        own.step(t, dt, is_pf, clks)
                if not (0 < dt < 2.0) or s2[1] != seq + 1:
                    continue
                C = Fp if is_pf else Dc
                C.ph_time += dt
                C.rs_t.append(C.ph_time); C.rs_x.append(nr)
                if C.rs_t[-1] - C.rs_t[0] > 2 * PERIOD_HIST_S:        # keep the last PERIOD_HIST_S .. 2x that of the phase's own steps
                    k = bisect.bisect_left(C.rs_t, C.rs_t[-1] - PERIOD_HIST_S)
                    del C.rs_t[:k]; del C.rs_x[:k]
                if C.mode == "idle":
                    if C.is_pf:
                        C.mode = "follow"
                        dlog(C.name, "follow_decode", None, f"prefill follows the decode cap until the median prefill wave > {PF_WAVE_MIN_S} s (Q9)")
                    elif own is not None:
                        late = t - tg0 > SUSTAINED_MAX_S
                        clk = own.clock(late)
                        if clk is None and not late:
                            continue
                        g0 = nearest_gear(START_PRIOR * clk) if clk else START
                        summary.update(decode_sustained_mhz=clk, decode_start_gear=g0, decode_start_pct=pct(g0), decode_start_wait_s=round(t - tg0, 2))
                        dlog("ctl", "decode_start", g0, f"decode clock {clk} MHz from {len(own.mhz)} samples, {t - tg0:.1f} s after the first step")
                        own = None
                        start_search(C, "initial", g0, t, "own decode clock")
                    else:
                        start_search(C, "initial", START, t, "first step of this phase")
                if C.mode in ("reuse", "follow"):
                    continue
                g = want(C)
                if gear_at(t) != g or not (settled(t, dt) if REVIEW67 else (t - S["last_switch"]) >= SETTLE_S):
                    continue
                e0 = gpu.energy_at(t); e1 = gpu.energy_at(t + dt)
                if e0 is None or e1 is None:
                    continue
                tok = (tot - dec) if C.is_pf else tot
                if C.mode == "search":
                    if C.trial is None or C.trial["gear"] != g:
                        C.new_trial(g)
                    acc = C.trial
                else:
                    if C.mon is None:
                        C.mon = dict(dt=0.0, tok=0, E=0.0, n=0, rsum=0.0)
                    acc = C.mon
                acc["dt"] += dt; acc["tok"] += tok; acc["E"] += e1 - e0; acc["n"] += 1; acc["rsum"] += nr
                acc["csum"] = acc.get("csum", 0.0) + ctx      # f3lc (logged load only for the other variants)
                if C.mode == "search":
                    acc["rmin"] = nr if acc["rmin"] is None else min(acc["rmin"], nr)
                    acc["rmax"] = nr if acc["rmax"] is None else max(acc["rmax"], nr)
                    if acc["t0"] is None:
                        acc["t0"] = t
                    acc["s1"] += dt; acc["s2"] += dt * dt; acc["r2"] = acc.get("r2", 0.0) + nr * nr
                    if ADAPT and not C.is_pf and acc["dt"] >= TRIAL_MIN_S and acc["n"] >= ADAPT_MIN_STEPS and acc["tok"] > 0 \
                            and (not ADAPT_STRICT or (acc["tok"] >= ADAPT_MIN_TOK and run_cv(acc) <= ADAPT_RUN_CV)):
                        m = acc["s1"] / acc["n"]; var = max(acc["s2"] / acc["n"] - m * m, 0.0)
                        if m > 0 and math.sqrt(var / acc["n"]) / m <= ADAPT_SE:   # f135a: enough steps, steady step time
                            acc["win"] = "adaptive"
                            close_trial(C, t + dt)
                            continue
                    if acc["dt"] >= TRIAL_S and not acc["looked"]:
                        # G3 (ours): at TRIAL_S look for the load period of the phase's running count; the window then ends after
                        # the next whole number of periods (>= TRIAL_S). No period (< PERIOD_MAX_S) found: fixed TRIAL_S.
                        acc["looked"] = True
                        k0 = bisect.bisect_left(C.rs_t, C.rs_t[-1] - PERIOD_HIST_S)
                        T, terr = detect_period(C.rs_t[k0:], C.rs_x[k0:], relative_grid=REVIEW67)
                        if T is not None:
                            acc["T"] = round(T, 3); acc["T_err"] = round(terr, 4)
                            acc["target"] = math.ceil(TRIAL_S / T - 1e-9) * T; acc["win"] = "periods"
                    if acc["dt"] >= acc["target"] and acc["tok"] > 0:
                        close_trial(C, t + dt)
                elif acc["dt"] >= DRIFT_WINDOW_S and acc["tok"] > 0:
                    monitor(C, t + dt)
            apply(want(owner()), owner().name)
        rc = proc.wait() if proc.poll() is not None or not stop["sig"] else 143
    except Exception as exc:
        dlog("ctl", "error", None, repr(exc))
        raise
    finally:
        gpu.reset()
        dlog("ctl", "end", None, "reset clocks (unlocked)")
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
        tot_t = sum(S["gear_time"].values()) or 1.0
        phases = {}
        for C in (Dc, Fp):
            if C.mode == "search" and C.search is not None:     # unfinished search: keep its state in the summary
                C.search_info.update(unfinished=True, measured={str(k): dict(mhz=mhz(k), pct=pct(k), edp_per_tok=v) for k, v in sorted(C.search.R.items())},
                                     events=[list(e) for e in C.search.log], pending_gear=C.search.pending)
            best_meas = None
            if C.mode == "search" and C.search is not None and C.search.R:
                best_meas = min(sorted(C.search.R), key=C.search.R.get)
            final = C.held if C.mode in ("hold", "reuse") else best_meas
            # fix 1 (Deniz t438u): a restart that is still searching when the workload ends does not erase the last finished search.
            # C.held keeps the result of the last finished search of this phase (restart searches never clear it).
            restart_unfinished = C.mode == "search" and C.held is not None
            if restart_unfinished:
                final = C.held
            phases[C.name] = dict(state=C.mode, held_gear=C.held, held_mhz=mhz(C.held) if C.held is not None else None,
                                  held_pct=pct(C.held) if C.held is not None else None,
                                  best_measured_gear=final, best_measured_mhz=mhz(final) if final is not None else None,
                                  best_measured_pct=pct(final) if final is not None else None,
                                  restart_unfinished=restart_unfinished,
                                  final_note=("restart unfinished: reported cap = result of the last finished search" if restart_unfinished else ""),
                                  phase_time_s=round(C.ph_time, 2), n_trials=len(C.trials),
                                  n_trials_rejected=sum(1 for r in C.trials if not r["accepted"]),
                                  n_searches=len(C.searches), searches=C.searches, trials=C.trials, monitor=C.monitor)
        summary.update(rc=rc, switches=S["switches"], switch_follow_s=S["follow_s"], phases=phases,
                       n_waves=len(waves), median_wave_s=st.median(waves) if waves else None,
                       gear_time_share={f"{pct(k)}% ({mhz(k)} MHz)": round(v / tot_t, 4) for k, v in sorted(S["gear_time"].items())},
                       hook_msgs=hook.n, hook_missing=hook.last_seq - hook.n,
                       wall_s=round(time.monotonic() - t0, 2), lock_after_reset=gpu.locked, clocks_after_reset=gpu.applied_clocks(), **gen)
        (out / "gs_summary.json").write_text(json.dumps(summary, indent=1, default=str))
        # ---- G6: store this run's caps for the next run of the shape ----
        if a.memory and a.shape and not OFF:
            ent = dict(memory.get(a.shape) or {})
            ent.update(gen_window_s=gen.get("gen_window_s"), max_ref_mhz=REF, gpu=summary["gpu"], t=time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                       source_run=str(out))
            if not reuse:
                for nm in ("decode", "prefill"):
                    p = phases[nm]
                    ent[nm + "_mhz"] = p["best_measured_mhz"]; ent[nm + "_pct"] = p["best_measured_pct"]
                    ent[nm + "_settled"] = p["state"] == "hold"
                    # a prefill phase that only followed decode stores None (a reuse then follows the decode cap)
            memory[a.shape] = ent
            try:
                a.memory.parent.mkdir(parents=True, exist_ok=True)
                tmpf = a.memory.with_suffix(".tmp"); tmpf.write_text(json.dumps(memory, indent=1)); os.replace(tmpf, a.memory)
            except OSError as e:
                print(f"[gs] memory write failed: {e}", file=sys.stderr)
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
