"""SIMULATION ONLY (no GPU): gs search variants v3 / f1 / f3 / f13 / f135 driven by the measured static sweeps (sim_static.py model).
Same run model as sim_static.run: a run is W s of work at 100 %; at cap c, time per unit tr(c), energy per unit er(c); one trial =
SETTLE_S + TRIAL_S wall s at the gear with EDP noise N(0, sigma) on the energy term; after the search the chosen gear is held.
Variant knobs: start gear (100 % or 0.90 x sustained), extra downward walk step (f1), upward probe to 100 % (f135).
Sustained clock as a fraction of the max clock (assumed): 4070Ti 0.91 (des02 log: 2865/3150), RTXPRO6000 0.99 (apl21: start 89 %),
A100 / 5090 1.00 (no log; assumption). The static curves are whole-run curves (prefill and decode mixed), so the prefill-only
effect of the upward probe is not modelled. Reports EDP, energy and time vs uncapped and the gap to the per-shape best static cap.
usage: python3 sim_variants.py [seeds] [sigma ...]"""
import random, statistics as st, sys
from collections import defaultdict
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1])); sys.path.insert(0, str(Path(__file__).resolve().parent))
from flydvfs_gs.golden import Search, radius_for
from sim_static import load, interp, CAPS, GRID, SETTLE_S, TRIAL_S

SUSTAINED = {"A100": 1.00, "5090": 1.00, "4070Ti": 0.91, "RTXPRO6000": 0.99}
# name: (start at 0.90 x sustained, extra walk steps, upward probe, noise-floor tie band)
# #4 (drift monitor), #6 (period grid) and #7 (settle check) change trial windows and restarts, which this stationary model
# does not have, so f135 here = f13 + #5 only and f13all = f13 + #3 + #5.
VARIANTS = {"v3": (False, 0, False, 0.0), "f1": (False, 1, False, 0.0), "f3": (True, 0, False, 0.0), "f13": (True, 1, False, 0.0),
            "f13+#3": (True, 1, False, 0.03), "f135": (True, 1, True, 0.0), "f13all": (True, 1, True, 0.03)}

def run(s, gpu, variant, sigma, rng, trend=0.0):
    low_start, extra, up, tie = VARIANTS[variant]
    REF, card = GRID[gpu]
    card = [c for c in card if c <= REF]
    gears = [c for c in card if c >= 0.6 * REF - 1e-9 and c < REF] + [REF]
    pct = [100.0 * g / REF for g in gears]
    top = len(gears) - 1
    start = min(range(len(gears)), key=lambda i: abs(gears[i] - 0.90 * SUSTAINED[gpu] * REF)) if low_start else top
    srch = Search(start=start, floor=0, radius=radius_for(len(card)), reward_default=None, smooth=True, extra_probe=extra,
                  ceil=top if up else None, tie=tie)
    left = s["W"]; E = T = 0.0; ntr = 0
    def spend(p, wall):
        nonlocal left, E, T
        tr, er = interp(s["tr"], p), interp(s["er"], p)
        work = min(wall / tr, left); left -= work; E += work * er; T += work * tr
    g = srch.want(); finished = True
    while g is not None:
        spend(pct[g], SETTLE_S + TRIAL_S); ntr += 1
        if left <= 1e-9: finished = False; break
        # trend: load confound (batch drains during the run, so EDP per token of later trials reads worse): +trend per trial
        e_ = interp(s["er"], pct[g]) * (1 + rng.gauss(0, sigma)) * (1 + trend * (ntr - 1)); t_ = interp(s["tr"], pct[g])
        g = srch.report(g, e_ * t_, e_, t_)
    if finished:
        spend(pct[srch.result], 1e12)
    best = min(s["tr"][c] * s["er"][c] for c in CAPS)
    e, t = E / s["W"], T / s["W"]
    return dict(dEDP=100 * (e * t - 1), dE=100 * (e - 1), dT=100 * (t - 1), gap=100 * (e * t - best), trials=ntr,
                chosen=pct[srch.result] if finished else None, finished=finished)

def main(seeds=100, sigmas=(0.03,), trends=(0.0, 0.02)):
    data = load()
    print(f"SIMULATION ONLY: static-curve replay, {seeds} seeds per shape; values = mean over shapes of the median over seeds")
    out = {}
    for sigma, trend in [(a, b) for b in trends for a in sigmas]:
        print(f"\nsigma(5 s trial) = {sigma:.0%}, load-confound trend = +{trend:.0%} per trial")
        print(f"{"GPU":11s} {"variant":7s} {'EDP %':>7s} {'energy %':>8s} {'time %':>7s} {'gap pp':>7s} {'worst gap':>9s} {'trials':>6s} {'cap %':>6s}  (best static EDP %)")
        for gpu in ("4070Ti", "RTXPRO6000", "A100", "5090"):
            shapes = sorted(k for k in data if k[0] == gpu)
            best = st.mean(100 * (min(data[k]["tr"][c] * data[k]["er"][c] for c in CAPS) - 1) for k in shapes)
            for v in VARIANTS:
                per = {k: [run(data[k], gpu, v, sigma, random.Random(sd * 7919 + hash(k[1]) % 1000), trend) for sd in range(seeds)] for k in shapes}
                m = lambda f: st.mean(st.median(f(r) for r in per[k]) for k in shapes)
                worst = max(st.median(r["gap"] for r in per[k]) for k in shapes)
                cap = st.mean(st.median(r["chosen"] for r in per[k] if r["chosen"] is not None) for k in shapes if any(r["chosen"] for r in per[k]))
                row = dict(dEDP=m(lambda r: r["dEDP"]), dE=m(lambda r: r["dE"]), dT=m(lambda r: r["dT"]), gap=m(lambda r: r["gap"]),
                           worst=worst, trials=m(lambda r: r["trials"]), cap=cap, best=best)
                out[(sigma, trend, gpu, v)] = row
                print(f"{gpu:11s} {v:7s} {row['dEDP']:7.1f} {row['dE']:8.1f} {row['dT']:7.1f} {row['gap']:7.1f} {worst:9.1f} {row['trials']:6.1f} {cap:6.1f}  ({best:.1f})")
    return out

if __name__ == "__main__":
    a = sys.argv[1:]
    main(int(a[0]) if a else 100, tuple(float(x) for x in a[1:]) or (0.03,))
