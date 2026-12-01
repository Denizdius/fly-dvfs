#!/usr/bin/env python3
"""Offline unit test / simulator for the h7 neighbor-pair search (snap_h7/flydvfs_h7/search.py).

Synthetic EDP curves = the measured static generation-window EDP ratios per GPU and shape
(static_apl11_v2 / static_apl18_v2 / static_des02_v2 / static_apl21_v2 vs the standing 100% baselines),
interpolated to the 2.5% grid with a local quadratic through the 3 nearest measured levels.
Each accepted pair returns g = 1 - EDP(c)/EDP(h) * (1 + eps), eps ~ N(0, sigma) (sigma = pair EDP noise;
measured h5 within-level CV about 4%). A pair is rejected by the load-match check with probability p_rej.
Pair cost = 2 blocks x (D discard + 2D measure) = 6D of generation time; pairs only start while the
testing time stays <= 15% of elapsed generation time (both blocks counted, same as h5).
Run EDP proxy = time-weighted mean EDP ratio of the level in use (test blocks included).
usage: sim_h7.py scripts/grokbot/h7_sim/static_edp_per_shape.csv [--seeds 200]   (CSV = generation-window EDP ratios per GPU/shape/cap, t349u analysis)"""
import argparse, csv, random, statistics as st, sys
from collections import defaultdict
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "snap_h7"))
from flydvfs_h7.search import Search

GPU = {  # start (free first jump), D seconds (typical on h5 runs), max MHz
    "A100": dict(start=0.90, D=0.30, maxc=1410),
    "5090": dict(start=0.90, D=1.40, maxc=3105),
    "4070Ti": dict(start=0.85, D=1.50, maxc=3150),
}   # RTX PRO 6000 left out: only 100% and 90% are measured, so its curve below 90% would be pure extrapolation

def load(path):
    cur = defaultdict(dict); dur = {}
    for r in csv.DictReader(open(path)):
        g, s, c = r["gpu"], r["shape"], int(r["cap"]) / 100
        cur[(g, s)][c] = float(r["edp_ratio"])
        if int(r["cap"]) == 100:
            dur[(g, s)] = float(r["duration_s"])
    return cur, dur

def interp(pts):
    xs = sorted(pts)
    def f(x):
        x = round(x, 4)
        if x in pts:
            return pts[x]
        if x < xs[0]:   # linear extrapolation below the lowest measured cap
            a, b = xs[0], xs[1]
            return pts[a] + (pts[a] - pts[b]) / (b - a) * (a - x)
        near = sorted(xs, key=lambda v: abs(v - x))[:3]
        if len(near) < 3:
            a, b = sorted(near)
            return pts[a] + (pts[b] - pts[a]) * (x - a) / (b - a)
        (x0, x1, x2) = near; y0, y1, y2 = pts[x0], pts[x1], pts[x2]
        return (y0 * (x - x1) * (x - x2) / ((x0 - x1) * (x0 - x2)) + y1 * (x - x0) * (x - x2) / ((x1 - x0) * (x1 - x2))
                + y2 * (x - x0) * (x - x1) / ((x2 - x0) * (x2 - x1)))
    return f

def run(edp, T, D, start, sigma, p_rej, rng, **kw):
    s = Search(start=start, **kw)
    t = 0.0; samp = 0.0; acc = 0.0; pairs = 0; rej = 0
    pc = 6 * D
    while t < T:
        c = s.next_cand()
        if c is not None and samp + pc <= 0.15 * max(t, 1e-9):
            h = s.hold; w = min(pc, T - t)          # last pair may be cut by the end of the run
            acc += w / 2 * edp(h) + w / 2 * edp(c); t += pc; samp += w; pairs += 1
            if rng.random() < p_rej:
                rej += 1; continue
            s.add(1 - edp(c) / edp(h) * (1 + rng.gauss(0, sigma)))
        else:
            dt = min(1.0, T - t); acc += dt * edp(s.hold); t += dt
    return dict(final=s.hold, run_edp=acc / T, pairs=pairs, rej=rej, moves=s.moves, state=s.state, samp=samp / T, log=s.log)

def main():
    ap = argparse.ArgumentParser(); ap.add_argument("csv"); ap.add_argument("--seeds", type=int, default=200)
    a = ap.parse_args()
    cur, dur = load(a.csv)
    grid = [round(0.50 + 0.025 * i, 4) for i in range(20)]   # 0.50 .. 0.975
    print("h7 simulator: thr 0.5%, z 1.96, min 2 / max 6 pairs per comparison, 5% then 2.5% steps, floor 50%, budget 15%")
    for sigma, p_rej in [(0.0, 0.0), (0.02, 0.2), (0.04, 0.2), (0.06, 0.25)]:
        print(f"\n=== pair EDP noise sigma {100*sigma:.0f}%, load-match reject prob {p_rej:.2f} ===")
        print(f"{'GPU':11s} {'shapes':>6s} {'best2.5':>7s} {'final med':>9s} {'|final-best| med':>16s} {'run EDP med':>11s} {'best EDP':>8s} {'start EDP':>9s} {'regret med (pp)':>15s} {'pairs med':>9s} {'samp med':>8s} {'deeper than start':>17s} {'worse than start':>16s}")
        for g, P in GPU.items():
            shapes = [s for (gg, s) in cur if gg == g]
            fin, gap, re, be, se, reg, prs, sm, deeper, worse = [], [], [], [], [], [], [], [], 0, 0
            for sh in shapes:
                f = interp(cur[(g, sh)]); T = dur[(g, sh)]
                best = min(grid, key=f)
                rng = random.Random(hash((g, sh, sigma)) & 0xffffffff)
                for k in range(a.seeds if sigma > 0 else 1):
                    r = run(f, T, P["D"], P["start"], sigma, p_rej, rng)
                    fin.append(r["final"]); gap.append(abs(r["final"] - best)); re.append(r["run_edp"])
                    be.append(f(best)); se.append(f(P["start"])); reg.append(100 * (r["run_edp"] - f(best)))
                    prs.append(r["pairs"]); sm.append(r["samp"])
                    deeper += r["final"] < P["start"] - 1e-9
                    worse += r["run_edp"] > f(P["start"]) + 1e-9
            n = len(fin)
            print(f"{g:11s} {len(shapes):6d} {st.median([min(grid, key=interp(cur[(g, s)])) for s in shapes]):7.3f} {st.median(fin):9.3f} {st.median(gap):16.3f} "
                  f"{st.median(re):11.3f} {st.median(be):8.3f} {st.median(se):9.3f} {st.median(reg):15.2f} {st.median(prs):9.0f} {100*st.median(sm):7.1f}% "
                  f"{100*deeper/n:16.0f}% {100*worse/n:15.0f}%")
    # per-shape detail at sigma 4%
    print("\n=== per shape, sigma 4%, p_rej 0.2 (median over seeds) ===")
    print(f"{'GPU':11s} {'shape':22s} {'T(s)':>6s} {'best':>5s} {'bestEDP':>7s} {'final':>5s} {'p10-p90 final':>13s} {'runEDP':>6s} {'startEDP':>8s} {'pairs':>5s}")
    for g, P in GPU.items():
        for sh in sorted(s for (gg, s) in cur if gg == g):
            f = interp(cur[(g, sh)]); T = dur[(g, sh)]; best = min(grid, key=f)
            rng = random.Random(7); rs = [run(f, T, P["D"], P["start"], 0.04, 0.2, rng) for _ in range(a.seeds)]
            fs = sorted(r["final"] for r in rs)
            print(f"{g:11s} {sh:22s} {T:6.0f} {best:5.3f} {f(best):7.3f} {st.median(fs):5.3f} {fs[len(fs)//10]:6.3f}-{fs[9*len(fs)//10]:5.3f} "
                  f"{st.median(r['run_edp'] for r in rs):6.3f} {f(P['start']):8.3f} {st.median(r['pairs'] for r in rs):5.0f}")
    # one trace
    g, sh = "A100", "alpaca_b8"
    f = interp(cur[(g, sh)]); r = run(f, dur[(g, sh)], GPU[g]["D"], GPU[g]["start"], 0.04, 0.2, random.Random(1))
    print(f"\nexample trace {g} {sh} (sigma 4%):")
    for e in r["log"]:
        print("  ", e[0], e[1], e[2], e[3], None if e[4] is None else round(e[4], 4), None if e[5] is None else round(e[5], 4), e[6])

if __name__ == "__main__":
    main()
