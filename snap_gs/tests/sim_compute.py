"""SIMULATION ONLY (no GPU): what happens to f3 / f13 / f135 / f13all when the load needs MORE clock than the 0.90 x sustained start.
Synthetic analytic load model on the des02 grid (RTX 4070 Ti, 210..3150 MHz in 15 MHz steps, sustained clock 91 % of max,
so the f3 start is 0.90 x 91 % ~= 82 %). Relative clock f = min(cap, sustained) / sustained (a cap above the sustained clock
does nothing). Roofline load model (see model()): time flat above a knee clock k, rising below it; power = static + dynamic
x f^A x activity. k is chosen so the EDP optimum sits at a target cap. PS, A, NS are assumptions (ours); with the knee set for
a 73 % optimum the model gives about -25 % energy for +5 % time (des02 2B static sweep: about -35 % for +2 to +8 %).
Scenarios:
  static: one load for the whole run, EDP optimum at 75 / 85 / 90 / 100 % (100 % = optimum at or above the sustained clock)
  shift : the run starts memory-bound (opt 73 %), then at 40 % of the work turns compute-bound (opt at/above sustained), e.g.
          a long-prompt prefill-heavy phase. The power change at the held cap feeds GPOEO's drift rule: fluctuation > 0.30 ->
          local restart from the held cap, >= 0.50 -> full restart from 100 % (one monitor window = 5 s after the shift).
usage: python3 sim_compute.py [seeds] [sigma]"""
import random, statistics as st, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from flydvfs_gs.golden import Search, radius_for

PS, A = 0.25, 2.6
REF = 3150; CARD = list(range(210, REF + 1, 15)); SUST = 0.91
GEARS = [c for c in CARD if c >= 0.6 * REF - 1e-9 and c < REF] + [REF]; PCT = [100.0 * g / REF for g in GEARS]; TOP = len(GEARS) - 1
RAD = radius_for(len(CARD)); SETTLE_S, TRIAL_S = 0.3, 5.0; W = 300.0   # 300 s of work at 100 %
START82 = min(range(len(GEARS)), key=lambda i: abs(GEARS[i] - 0.90 * SUST * REF))
VARIANTS = {"v3": (TOP, 0, False, 0.0), "f3": (START82, 0, False, 0.0), "f13": (START82, 1, False, 0.0),
            "f135": (START82, 1, True, 0.0), "f13all": (START82, 1, True, 0.03),
            "f3+tput": (START82, 0, False, 0.0), "f135+tput": (START82, 1, True, 0.0)}
# +tput (sim only, not in the controller): an extra restart trigger on the step time at the held cap (change > 15 % of the relative slowdown -> local
# restart). GPOEO's power-only rule misses a load that turns compute-bound while capped: the GPU is busy either way.

NS = 30   # softness of the roofline knee
def model(k):
    """k = knee: relative clock below which the step becomes compute-limited (roofline, soft max). Time is flat above the knee
    and grows ~ k / f below it. Power = static + dynamic x f^A x activity, activity = compute-busy share (0.5 + 0.5 u), so a
    compute-bound load draws more power at the same clock (that is what GPOEO's drift rule sees on a shift)."""
    def raw(f): return (1 + (k / f) ** NS) ** (1 / NS)
    def tr(p): f = min(p / 100, SUST) / SUST; return raw(f) / raw(1.0)
    def pw(p):
        f = min(p / 100, SUST) / SUST; u = min(1.0, (k / f) / raw(f))
        u1 = min(1.0, k / raw(1.0)); return (PS + (1 - PS) * f ** A * (0.5 + 0.5 * u)) / (PS + (1 - PS) * (0.5 + 0.5 * u1))
    return tr, pw

def opt_cap(b):
    tr, pw = model(b); return min(PCT, key=lambda p: pw(p) * tr(p) ** 2)

def b_for(target):
    ks = [i / 1000 for i in range(300, 1301)]
    return min(ks, key=lambda k: (abs(opt_cap(k) - min(target, 100 * SUST)), k if target < 100 * SUST else -k))

def run(phases, variant, sigma, rng):
    """phases: list of (work fraction, b). Returns energy, time relative to uncapped, plus info."""
    start, extra, up, tie = VARIANTS[variant]
    E = T = 0.0; held = None; info = dict(trials=0, restarts=[])
    def new_search(s0):
        return Search(start=s0, floor=0, radius=RAD, reward_default=None, smooth=True, extra_probe=extra, ceil=TOP if up else None, tie=tie)
    srch = new_search(start); g = srch.want()
    for i, (frac, b) in enumerate(phases):
        tr, pw = model(b); left = frac * W
        if i > 0 and held is not None:     # GPOEO drift rule on the power change at the held cap (5 s window after the shift)
            tr0, pw0 = model(phases[i - 1][1]); p0, p1 = pw0(PCT[held]), pw(PCT[held])
            fl = abs(p1 - p0) / ((p0 + p1) / 2)
            t0_, t1_ = tr0(PCT[held]), tr(PCT[held]); ft = abs(t1_ - t0_) / ((t0_ + t1_) / 2)
            if fl > 0.30 or (variant.endswith("+tput") and ft > 0.15):
                kind = "local" if fl < 0.5 else "full"
                info["restarts"].append(kind)
                srch = new_search(held if kind == "local" else TOP); g = srch.want()
        while left > 1e-9:
            if g is not None:              # one trial
                wall = SETTLE_S + TRIAL_S; work = min(wall / tr(PCT[g]), left)
                left -= work; E += work * pw(PCT[g]) * tr(PCT[g]); T += work * tr(PCT[g]); info["trials"] += 1
                e_ = pw(PCT[g]) * tr(PCT[g]) * (1 + rng.gauss(0, sigma)); t_ = tr(PCT[g])
                g = srch.report(g, e_ * t_, e_, t_)
                if g is None:
                    held = srch.result
            else:                          # hold until the phase ends
                p = PCT[held]; E += left * pw(p) * tr(p); T += left * tr(p); left = 0
        info.setdefault("held", []).append(PCT[held] if held is not None else None)
    E0 = sum(f * W for f, b in phases); T0 = E0      # uncapped: tr = pw = 1 at 100 % (cap >= sustained)
    best = None
    return dict(dE=100 * (E / E0 - 1), dT=100 * (T / T0 - 1), dEDP=100 * (E * T / (E0 * T0) - 1), **info)

def main(seeds=100, sigma=0.03):
    print(f"SIMULATION ONLY (analytic load model, des02 grid, start f3 = {PCT[START82]:.1f} %), {seeds} seeds, sigma {sigma:.0%}")
    scen = []
    for tgt in (75, 85, 90, 100):
        b = b_for(tgt); scen.append((f"static, optimum {opt_cap(b):.0f} %", [(1.0, b)]))
    b0, b1 = b_for(73), b_for(100)
    scen.append((f"shift {opt_cap(b0):.0f} % -> {opt_cap(b1):.0f} % at 40 %", [(0.4, b0), (0.6, b1)]))
    b2 = b_for(90)
    scen.append((f"shift {opt_cap(b0):.0f} % -> {opt_cap(b2):.0f} % at 40 %", [(0.4, b0), (0.6, b2)]))
    for name, ph in scen:
        # best static cap for the whole run (one cap for all phases), for reference
        def static(p):
            E = sum(f * model(b)[1](p) * model(b)[0](p) for f, b in ph); T = sum(f * model(b)[0](p) for f, b in ph)
            return E * T
        bs = min(PCT, key=static); tot = sum(f for f, _ in ph)
        print(f"\n{name}   (best single static cap {bs:.0f} %: EDP {100 * (static(bs) / tot ** 2 - 1):+.1f} %)")
        print(f"  {'variant':7s} {'EDP %':>7s} {'energy %':>8s} {'time %':>7s} {'trials':>6s}  held cap(s) per phase, restarts")
        for v in VARIANTS:
            rs = [run(ph, v, sigma, random.Random(sd * 7919 + 17)) for sd in range(seeds)]
            med = lambda k: st.median(r[k] for r in rs)
            held = [st.median([r["held"][i] for r in rs if r["held"][i] is not None] or [float("nan")]) for i in range(len(ph))]
            rst = {}
            for r in rs:
                for k in r["restarts"]: rst[k] = rst.get(k, 0) + 1
            print(f"  {v:7s} {med('dEDP'):7.1f} {med('dE'):8.1f} {med('dT'):7.1f} {med('trials'):6.0f}  {' / '.join(f'{h:.0f}' for h in held)}  {rst or ''}")

if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 100, float(sys.argv[2]) if len(sys.argv) > 2 else 0.03)
