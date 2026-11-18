"""grokbot h2: model-based clock controller with a shared decision layer (fork only).

Signal layer (--signal / FLYDVFS_SIGNAL):
  hook  : vLLM scheduler hook (flydvfs/hook/sitecustomize.py); per step: tokens, decode seqs, requests,
          context sum, waiting requests. Free.
  gpm   : NVML GPM SM util + DRAM BW util (Hopper/Blackwell only; 5090 yes, 4070 Ti / A100 no). Free.
          With the hook it is a correction factor on the hook's estimate; alone it is the estimate.
  cupti : CUPTI PM sampler sm/dram throughput. COSTLY (+10-20 % energy from disabled clock gating);
          kept for comparison only.
  auto  : hook (+ gpm correction where supported); never cupti.
Decision layer (shared): every step's compute share s is estimated from a per-card step-time model
  t_step(r) = c0 + c1/r + a*Wm + b*Wc/r  (c1/r = clock-bound fixed per-step work)   (r = SM clock / sustained clock, Wc = scheduled tokens,
                                   Wm = 1 + ctx/C0 = weight + KV reads)
fitted at startup by trying 4 clock levels on the real workload (calibration), then refined online
(ridge-regularised least squares toward the calibration fit, forgetting factor). Power model
P(r) = p0 + p1*r^2 fitted the same way from NVML energy. The clock for the next horizon minimises
  P(r)*t(r) + lambda*P(1)*t(r)
over the planned steps (Lagrangian allocation: memory-bound steps get low clocks, compute-heavy steps
high); lambda is adjusted online so the model-predicted cumulative slowdown tracks FLYDVFS_H2_SLOW.
Planning: the target follows the steps of the last max(0.5 s, 1.5 x switch latency) plus a lead on
waiting requests (prefill coming); hysteresis (>= 0.03 change, dwell >= switch latency).
FLYDVFS_FB_OBSERVE=1 = everything but no clock changes and no calibration switches."""

from __future__ import annotations

import json
import math
import os
import threading
import time
from collections import deque
from pathlib import Path

import numpy as np

from flydvfs.feedback import HookReceiver  # noqa: F401  (re-export)


class GpmSignal:
    """NVML GPM SM util / DRAM BW util every period_s in a thread (pynvml)."""

    def __init__(self, gpu: int, period_s: float = 0.2) -> None:
        import pynvml as N
        self.N = N
        N.nvmlInit()
        self.h = N.nvmlDeviceGetHandleByIndex(gpu)
        self.supported = bool(N.nvmlGpmQueryDeviceSupport(self.h).isSupportedDevice)
        self.period = period_s
        self.lock = threading.Lock()
        self.vals: deque = deque(maxlen=200)
        self._stop = threading.Event()
        if self.supported:
            self._t = threading.Thread(target=self._run, daemon=True)
            self._t.start()

    def _run(self) -> None:
        N = self.N
        a, b = N.nvmlGpmSampleAlloc(), N.nvmlGpmSampleAlloc()
        N.nvmlGpmSampleGet(self.h, a)
        ids = [N.NVML_GPM_METRIC_SM_UTIL, N.NVML_GPM_METRIC_DRAM_BW_UTIL]
        while not self._stop.wait(self.period):
            try:
                N.nvmlGpmSampleGet(self.h, b)
                g = N.c_nvmlGpmMetricsGet_t(); g.version = N.NVML_GPM_METRICS_GET_VERSION
                g.numMetrics = len(ids); g.sample1 = a; g.sample2 = b
                for i, m in enumerate(ids):
                    g.metrics[i].metricId = m
                N.nvmlGpmMetricsGet(g)
                sm, dram = (g.metrics[i].value for i in range(2))
                with self.lock:
                    self.vals.append((time.monotonic(), sm, dram))
            except Exception:
                pass
            a, b = b, a

    def window(self, t0: float, t1: float):
        with self.lock:
            xs = [(s, d) for t, s, d in self.vals if t0 <= t <= t1]
        if not xs:
            return None
        return sum(x[0] for x in xs) / len(xs), sum(x[1] for x in xs) / len(xs)

    def close(self) -> None:
        self._stop.set()


class RidgeModel:
    """y = X @ w, weighted least squares with forgetting and a ridge prior toward w0."""

    def __init__(self, n: int, forget: float = 0.995, prior_w: float = 1.0) -> None:
        self.A = np.zeros((n, n)); self.v = np.zeros(n)
        self.forget = forget; self.prior_w = prior_w
        self.w0: np.ndarray | None = None
        self.w = np.zeros(n)

    def add(self, x, y, weight: float = 1.0) -> None:
        x = np.asarray(x, float)
        self.A = self.forget * self.A + weight * np.outer(x, x)
        self.v = self.forget * self.v + weight * y * x

    def solve(self, nonneg: bool = True) -> np.ndarray:
        n = len(self.v)
        A = self.A.copy(); v = self.v.copy()
        if self.w0 is not None:
            scale = self.prior_w * max(1e-12, np.trace(A) / n)
            A += scale * np.eye(n); v += scale * self.w0
        else:
            A += 1e-9 * max(1e-12, np.trace(A)) * np.eye(n)
        try:
            w = np.linalg.solve(A, v)
        except np.linalg.LinAlgError:
            return self.w
        if nonneg:
            free = list(range(n))
            for _ in range(n):  # crude active-set NNLS
                neg = [i for i in free if w[i] < 0]
                if not neg:
                    break
                for i in neg:
                    free.remove(i)
                w = np.zeros(n)
                if free:
                    sub = np.ix_(free, free)
                    try:
                        w[free] = np.linalg.solve(A[sub], v[free])
                    except np.linalg.LinAlgError:
                        break
            w = np.maximum(w, 0)
        self.w = w
        return w


def h2_loop(process, nvml, nvml_lock, gpu, device, trace, cap, delay_s, output_dir: Path,
            hook, t_launch: float, samples=None) -> None:
    from flydvfs.control import _snap
    from flydvfs.fraction import window_throughputs

    env = os.environ.get
    observe = env("FLYDVFS_FB_OBSERVE", "0") == "1"
    signal = env("FLYDVFS_SIGNAL", "hook")
    slow_target = float(env("FLYDVFS_H2_SLOW", "0.05"))
    win = float(env("FLYDVFS_H2_WIN", "0.25"))
    r_min = float(env("FLYDVFS_H2_RMIN", "0.65"))
    c0 = float(env("FLYDVFS_H2_C0", "65536"))
    cal_levels = [float(x) for x in env("FLYDVFS_H2_CAL", "0.75,0.85,0.95,1.0").split(",")]
    cal_hold = float(env("FLYDVFS_H2_CAL_HOLD", "1.5"))
    measure_s = float(env("FLYDVFS_MEASURE_S", "3"))
    lam = float(env("FLYDVFS_H2_LAMBDA0", "0.3"))
    lam_gain = float(env("FLYDVFS_H2_LAMBDA_GAIN", "2.0"))
    hyst = float(env("FLYDVFS_H2_HYST", "0.03"))
    win_max = float(env("FLYDVFS_H2_WIN_MAX", "2.0"))
    cal_min_windows = int(env("FLYDVFS_H2_CAL_MIN", "4"))
    summary: dict = {"signal": signal, "observe": observe, "slow_target": slow_target, "win_s": win, "c0": c0}
    if signal == "cupti":
        print("[flydvfs] h2 WARNING: --signal cupti arms CUPTI PM sampling, which costs +10-20 % energy "
              "(disabled clock gating); use only for comparison", flush=True)

    gpm = None
    if signal in ("gpm", "auto"):
        try:
            gpm = GpmSignal(gpu)
            if not gpm.supported:
                print("[flydvfs] h2 GPM not supported on this GPU", flush=True)
                gpm = None
        except Exception as exc:
            print(f"[flydvfs] h2 GPM unavailable: {exc}", flush=True)
            gpm = None
    summary["gpm"] = gpm is not None
    use_hook = signal in ("hook", "auto") or (signal == "gpm" and hook is not None)

    # 1) start: first scheduler step (hook) or fixed delay
    if hook is not None and signal != "cupti":
        while process.poll() is None and hook.first_t is None:
            time.sleep(0.02)
    else:
        end = time.monotonic() + delay_s
        while process.poll() is None and time.monotonic() < end:
            time.sleep(0.05)
    summary["control_start_after_launch_s"] = round(time.monotonic() - t_launch, 2)

    # 2) sustained clock (unlocked)
    t_start = trace.now()
    sustained = None
    while process.poll() is None:
        time.sleep(0.25)
        if trace.now() - t_start < measure_s:
            continue
        sustained = trace.sustained_mhz(t_start, min_samples=15)
        if sustained or trace.now() - t_start > 120:
            break
    sustained = sustained or device.sm_max_mhz
    summary["sustained_mhz"] = sustained
    print(f"[flydvfs] h2 signal={signal} gpm={gpm is not None} sustained {sustained} MHz observe={observe}", flush=True)

    def mhz(r):
        return None if r >= 0.999 else _snap(r * sustained, device)

    state = {"locked": None, "switches": 0, "last_switch": -1e9}

    def apply(r):
        target = mhz(r)
        if observe or process.poll() is not None or target == state["locked"]:
            return False
        with nvml_lock:
            if target is None:
                nvml.unlock_sm_clock(gpu)
            else:
                nvml.lock_sm_clock(gpu, target)
        cap.set_lock(target)
        state["locked"] = target
        state["switches"] += 1
        state["last_switch"] = time.monotonic()
        return True

    def r_measured(tt0, tt1):
        rows = [r for r in list(trace._rows)[-60:] if tt0 <= r[0] <= tt1 and r[2]]
        if not rows:
            return None
        return sum(r[2] for r in rows) / len(rows) / sustained

    def window_features(msgs):
        n = len(msgs)
        if n < 2:
            return None
        ts = [m[0] for m in msgs]
        span = max(ts) - min(ts)
        busy = span * n / (n - 1)
        T = sum(m[2] for m in msgs) / n
        reqs = sum(m[4] for m in msgs)
        ctx = sum(m[5] for m in msgs) / n
        wm = 1.0 + ctx / c0
        waiting = max((m[6] for m in msgs), default=0) if len(msgs[0]) > 6 else 0
        running = max((m[7] for m in msgs), default=0) if len(msgs[0]) > 7 else 0
        return {"running": running, "n": n, "busy": busy, "step_t": busy / n, "Wc": T, "Wm": wm, "tokens": sum(m[2] for m in msgs),
                "reqs": reqs / n, "ctx": ctx, "waiting": waiting}

    tmodel = RidgeModel(5, forget=float(env("FLYDVFS_H2_FORGET", "0.995")), prior_w=float(env("FLYDVFS_H2_PRIOR", "0.5")))
    pmodel = RidgeModel(2, forget=float(env("FLYDVFS_H2_FORGET", "0.995")), prior_w=float(env("FLYDVFS_H2_PRIOR", "0.5")))
    log = (output_dir / "h2_decisions.csv").open("w")
    log.write("t,phase,r_target,r_meas,step_t,Wc,Wm,reqs,ctx,waiting,s_hook,s_ext,s_plan,lambda,pred_slow,cum_slow,power_w,energy_j,tokens,jpt\n")

    def read_window(dt):
        with nvml_lock:
            e0 = nvml.total_energy_mj(gpu)
        t0, tt0 = time.monotonic(), trace.now()
        msgs = []
        while True:
            time.sleep(dt)
            if hook is not None:
                msgs += [m for m in hook.take() if m[0] >= t0]
            if hook is None or len(msgs) >= 3 or time.monotonic() - t0 >= win_max or process.poll() is not None:
                break
        with nvml_lock:
            e1 = nvml.total_energy_mj(gpu)
        t1, tt1 = time.monotonic(), trace.now()
        return t0, t1, tt0, tt1, (e1 - e0) / 1000.0, msgs

    def learn(f, rm, power):
        if f is None or rm is None or f["busy"] < 0.7 * win:
            return False
        tmodel.add([1.0, 1.0 / rm, f["Wm"], f["Wc"] / rm, (f["Wm"] - 1.0) / rm], f["step_t"])
        pmodel.add([1.0, rm * rm], power)
        return True

    def s_of(f, w):
        c0_, c1, a, b, d = w
        att = d * (f["Wm"] - 1.0)
        den = c0_ + c1 + a * f["Wm"] + b * f["Wc"] + att
        return 0.5 if den <= 0 else (c1 + b * f["Wc"] + att) / den

    # 3) calibration: try levels on the real workload
    cal_feats = []
    cal = {"levels": cal_levels, "windows": 0, "latency_down_ms": None, "latency_up_ms": None}
    hook.take() if hook is not None else None
    if not observe and use_hook:
        for lv in cal_levels:
            if process.poll() is not None:
                break
            tsw = time.monotonic()
            apply(lv)
            target = mhz(lv)
            # switch latency = until the observed clock is within 30 MHz of the target (first two switches)
            if lv < 1.0 and cal["latency_down_ms"] is None:
                while time.monotonic() - tsw < 2.0:
                    with nvml_lock:
                        cur = nvml.current_sm_mhz(gpu)
                    if cur <= target + 30:
                        break
                    time.sleep(0.005)
                cal["latency_down_ms"] = round(1000 * (time.monotonic() - tsw), 1)
            if lv >= 1.0 and cal["latency_up_ms"] is None:
                while time.monotonic() - tsw < 2.0:
                    with nvml_lock:
                        cur = nvml.current_sm_mhz(gpu)
                    if cur >= 0.97 * sustained:
                        break
                    time.sleep(0.005)
                cal["latency_up_ms"] = round(1000 * (time.monotonic() - tsw), 1)
            end = time.monotonic() + cal_hold
            hard_end = time.monotonic() + 4 * cal_hold
            n_lv = cal["windows"]
            while process.poll() is None and (time.monotonic() < end or
                                              (cal["windows"] - n_lv < cal_min_windows and time.monotonic() < hard_end)):
                t0, t1, tt0, tt1, ej, msgs = read_window(win)
                f = window_features(msgs) if use_hook else None
                rm = r_measured(tt0, tt1)
                p = ej / max(1e-6, t1 - t0)
                if learn(f, rm, p):
                    cal["windows"] += 1
                    f["power"] = p; cal_feats.append(f)
                if f:
                    log.write(f"{trace.now():.2f},cal,{lv},{rm or 0:.3f},{f['step_t']:.5f},{f['Wc']:.1f},{f['Wm']:.3f},{f['reqs']:.1f},"
                              f"{f['ctx']:.0f},{f['waiting']},,,,,,,{p:.1f},{ej:.2f},{f['tokens']},{ej / max(1, f['tokens']):.5f}\n")
    w_t = tmodel.solve(); w_p = pmodel.solve(nonneg=False)
    prior_path = Path(env("FLYDVFS_H2_PRIOR_DIR", "/data/fly-dvfs-grokbot/h2_priors")) / (
        "".join(ch if ch.isalnum() else "_" for ch in str(getattr(device, "name", "gpu"))) + ".json")
    valid = cal["windows"] >= 8 and w_p[1] > 0 and w_p[0] >= 0 and float(np.sum(w_t)) > 0
    cal["valid"] = bool(valid)
    if valid:
        try:
            prior_path.parent.mkdir(parents=True, exist_ok=True)
            prior_path.write_text(json.dumps({"p_rel": float(w_p[0] / (w_p[0] + w_p[1]))}) + "\n")
        except Exception:
            pass
    else:
        # per-card prior (relative power split from an earlier valid calibration) or generic; time model:
        # constant compute share 0.6 at the mean step time seen so far
        p_rel = 0.15
        try:
            p_rel = float(json.loads(prior_path.read_text())["p_rel"]); cal["prior"] = str(prior_path)
        except Exception:
            cal["prior"] = "generic"
        pbar = max(1.0, float(np.mean([fc.get("power", 100.0) for fc in cal_feats])) if cal_feats else 100.0)
        w_p = np.array([p_rel * pbar, (1 - p_rel) * pbar])
        st_ = float(np.mean([fc["step_t"] for fc in cal_feats])) if cal_feats else 0.05
        w_t = np.array([0.4 * st_, 0.6 * st_, 0.0, 0.0, 0.0])
        print(f"[flydvfs] h2 calibration invalid ({cal['windows']} windows) -> prior {cal['prior']}", flush=True)
    tmodel.w0 = w_t.copy(); pmodel.w0 = w_p.copy()
    cal.update({"t_model_c0_c1_a_b_d": [float(x) for x in w_t], "p_model_p0_p1": [float(x) for x in w_p]})
    summary["calibration"] = cal
    print(f"[flydvfs] h2 calibration {json.dumps(cal)}", flush=True)
    latency = max(cal["latency_down_ms"] or 500, cal["latency_up_ms"] or 500) / 1000.0
    horizon = max(0.5, 1.5 * latency)
    dwell = max(0.3, latency)
    summary["horizon_s"] = horizon; summary["dwell_s"] = dwell

    grid = np.round(np.arange(r_min, 1.0001, 0.01), 3)

    def choose(s, lam_now, w_p):
        p0, p1 = w_p
        if p1 <= 0:  # power does not drop with clock (e.g. power-limited): only time matters
            return 1.0
        t = 1 - s + s / grid
        P = (p0 + p1 * grid * grid) / max(1e-6, p0 + p1)
        J = P * t + lam_now * t
        return float(grid[int(np.argmin(J))])

    def lam_for(svals, target):
        # bisection on log(lambda): mean predicted slowdown of the chosen clocks == target
        if not svals:
            return lam
        lo, hi = math.log(0.005), math.log(50.0)
        for _ in range(30):
            mid = 0.5 * (lo + hi); lm = math.exp(mid)
            sl = sum((1 - sv + sv / choose(sv, lm, w_p)) - 1.0 for sv in svals) / len(svals)
            if sl > target:
                lo = mid
            else:
                hi = mid
        return math.exp(0.5 * (lo + hi))

    lam = lam_for([s_of(fc, w_t) for fc in cal_feats], slow_target)
    summary["lambda_init"] = round(lam, 4)
    print(f"[flydvfs] h2 lambda_init {lam:.4f} from {len(cal_feats)} calibration windows", flush=True)
    ewma_pred = slow_target
    ewma_tau = float(env("FLYDVFS_H2_EWMA_S", "20"))
    run_max = 0
    recent: deque = deque()
    cum_pred = cum_dur = 0.0
    kappa = 1.0
    r_cur = 1.0
    hist_r = []
    while process.poll() is None:
        t0, t1, tt0, tt1, ej, msgs = read_window(win)
        dt = t1 - t0
        p = ej / max(1e-6, dt)
        rm = r_measured(tt0, tt1) or r_cur
        f = window_features(msgs) if use_hook else None
        if f is not None:
            learn(f, rm, p)
        if f is not None:
            w_t = tmodel.solve(); w_p_new = pmodel.solve(nonneg=False)
            if w_p_new[1] > 0 and w_p_new[0] >= 0:
                w_p = w_p_new
        s_hook = s_of(f, w_t) if f is not None else None
        s_ext = None
        if gpm is not None:
            g = gpm.window(t0, t1)
            if g is not None:
                smu, dram = g
                s_ext = max(0.02, min(1.0, 1.0 - dram / 100.0)) * min(1.0, smu / 100.0 + 0.2)
        elif signal == "cupti" and samples is not None:
            sample, _ = samples.latest()
            if sample and "sm_elapsed" in sample:
                parts = window_throughputs(sample["sm_active"], sample["sm_elapsed"], sample["dram_bytes"],
                                           (sample["end_ns"] - sample["start_ns"]) * 1e-9, getattr(samples, "peak", 1.0))
                if parts:
                    sm, dr = parts
                    s_ext = sm / max(1e-6, sm + dr)
        if s_hook is not None and s_ext is not None:
            kappa = 0.95 * kappa + 0.05 * max(0.7, min(1.3, s_ext / max(1e-3, s_hook)))
            s_now = s_hook * kappa
        else:
            s_now = s_hook if s_hook is not None else s_ext
        if s_now is None:
            log.write(f"{trace.now():.2f},idle,{r_cur},{rm:.3f},,,,,,,,,,{lam:.3f},,,{p:.1f},{ej:.2f},0,\n")
            continue
        recent.append((t1, s_now, f["busy"] if f else dt))
        while recent and recent[0][0] < t1 - horizon:
            recent.popleft()
        wsum = sum(x[2] for x in recent) or 1.0
        s_plan = sum(x[1] * x[2] for x in recent) / wsum
        if f is not None:
            run_max = max(run_max, f["running"])
        if f is not None and f["waiting"] > 0 and f["running"] < run_max:  # free slots + waiting: prefill next, lead upward
            fp = dict(f); fp["Wc"] = max(f["Wc"], float(env("FLYDVFS_H2_PREFILL_TOK", "2048")))
            s_plan = max(s_plan, s_of(fp, w_t))
        # predicted slowdown of the current clock on this window, budget tracking via lambda
        pred = (1 - s_now + s_now / max(r_min, rm)) - 1.0
        cum_pred += pred * dt; cum_dur += dt
        # anti-windup: track a ~20 s EWMA of the predicted slowdown; the cumulative term joins after 30 s
        al = min(1.0, dt / ewma_tau)
        ewma_pred += al * (pred - ewma_pred)
        err = ewma_pred - slow_target
        if cum_dur > 30.0:
            err = 0.5 * err + 0.5 * (cum_pred / cum_dur - slow_target)
        lam = min(50.0, max(0.005, lam * math.exp(max(-0.05, min(0.05, lam_gain * err * dt)))))
        r_tgt = choose(s_plan, lam, w_p)
        changed = False
        if abs(r_tgt - r_cur) >= hyst and time.monotonic() - state["last_switch"] >= dwell:
            try:
                changed = apply(r_tgt) or observe
            except Exception as exc:
                print(f"[flydvfs] h2 lock failed: {exc}", flush=True)
            if changed:
                r_cur = r_tgt
        hist_r.append((dt, r_cur))
        if f is not None:
            log.write(f"{trace.now():.2f},run,{r_tgt},{rm:.3f},{f['step_t']:.5f},{f['Wc']:.1f},{f['Wm']:.3f},{f['reqs']:.1f},{f['ctx']:.0f},"
                      f"{f['waiting']},{s_hook if s_hook is not None else ''},{'' if s_ext is None else round(s_ext, 3)},{s_plan:.3f},{lam:.3f},"
                      f"{pred:.4f},{cum_pred / max(1e-6, cum_dur):.4f},{p:.1f},{ej:.2f},{f['tokens']},{ej / max(1, f['tokens']):.5f}\n")
    log.close()
    if gpm is not None:
        gpm.close()
    tot = sum(d for d, _ in hist_r) or 1.0
    summary.update({
        "switches": state["switches"], "lambda_final": lam,
        "pred_slowdown": round(cum_pred / max(1e-6, cum_dur), 4),
        "mean_r": round(sum(d * r for d, r in hist_r) / tot, 4),
        "r_hist": {f"{b / 100:.2f}": round(sum(d for d, r in hist_r if int(round(r * 20)) * 5 == b) / tot, 3) for b in range(60, 101, 5)},
        "t_model_final": [float(x) for x in w_t], "p_model_final": [float(x) for x in w_p],
        "hook": None if hook is None else {"received": hook.received, "seq_gaps": hook.gaps,
                                           "first_step_after_launch_s": None if hook.first_wall is None else round(hook.first_wall - t_launch, 2)},
    })
    (output_dir / "h2_summary.json").write_text(json.dumps(summary, indent=1) + "\n")
    print(f"[flydvfs] h2 switches {state['switches']} mean_r {summary['mean_r']} pred_slow {summary['pred_slowdown']}", flush=True)
