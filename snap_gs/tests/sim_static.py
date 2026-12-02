"""SIMULATION ONLY (no GPU): flydvfs_gs.golden driven by our measured static sweeps (14 shapes x 9 caps per GPU).
Same model as /workspace/method_provenance/sim/sim_search.py: a run has W = dur(100 %) s of work; at cap c the time per
unit is tr(c) and the energy per unit er(c) (static sweep ratios, linearly interpolated between the 5 % points);
whole-run EDP ratio = (sum E / W) x (sum T / W). One trial = SETTLE_S + TRIAL_S wall seconds at the gear, returning
er x tr x (1 + N(0, sigma)) (sigma for a 5 s window). Assumptions: stationary workload, no prefill/decode split,
no clock-follow error inside the settle time, gear grids: RTX PRO 6000 = measured NVML list (301 clocks 180-2430 MHz,
7.5 MHz steps); A100 210-1410, RTX 5090 210-3105, RTX 4070 Ti 210-3150 assumed at 15 MHz steps.
usage: python3 sim_static.py [seeds] [sigma]"""
import csv, math, random, statistics as st, sys
from collections import defaultdict
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from flydvfs_gs.golden import Search, radius_for
import flydvfs_gs.golden as G

SETTLE_S, TRIAL_S = 0.3, 5.0
CAPS = [60, 65, 70, 75, 80, 85, 90, 95, 100]
GRID = {"A100": (1410, [210 + 15 * i for i in range(81)]), "5090": (3105, [210 + 15 * i for i in range(194)]),
        "4070Ti": (3150, [210 + 15 * i for i in range(197)]), "RTXPRO6000": (2430, [round(180 + 7.5 * i) for i in range(301)])}
HERE = Path(__file__).resolve().parent / "data"   # copies of the static sweep tables (A100/5090, apl21 v2, des02)
DATA = HERE / "static_edp_per_shape_a100_5090.csv"

def load():
    cur = defaultdict(dict)
    for r in csv.DictReader(open(DATA)):
        if r["gpu"] in ("A100", "5090"):
            cur[(r["gpu"], r["shape"])][int(r["cap"])] = (float(r["energy_j"]), float(r["duration_s"]))
    for r in csv.DictReader(open(HERE / "per_shape_all_caps.csv")):
        cur[("RTXPRO6000", r["shape"])][int(r["cap_pct"])] = (float(r["energy_j"]), float(r["duration_s"]))
    for r in csv.DictReader(open(HERE / "static_full_des02.csv")):
        cur[("4070Ti", r["shape"])][int(r["cap_pct_max"])] = (float(r["energy_j"]), float(r["duration_s"]))
    out = {}
    for k, v in cur.items():
        E0, T0 = v[100]
        out[k] = dict(W=T0, tr={c: v[c][1] / T0 for c in CAPS}, er={c: v[c][0] / E0 for c in CAPS})
    return out

def interp(tab, p):
    p = min(100.0, max(60.0, p))
    lo = max(c for c in CAPS if c <= p + 1e-9); hi = min(c for c in CAPS if c >= p - 1e-9)
    if hi == lo: return tab[lo]
    return tab[lo] + (tab[hi] - tab[lo]) * (p - lo) / (hi - lo)

def run(s, gpu, sigma, rng, rule="rel100", grid=None):
    REF, card = grid or GRID[gpu]
    card = [c for c in card if c <= REF]
    gears = [c for c in card if c >= 0.6 * REF - 1e-9 and c < REF] + [REF]
    pct = [100.0 * g / REF for g in gears]
    rad = radius_for(len(card))
    dflt = {"rel100": None, "off": None, "literal": 1e9}[rule]   # off (controller default, PENDING): rule inactive; rel100: denominator = 100 % reward (set below); literal: GPOEO RewardDefault 1.0 with an EDP/token reward ~1e-5 -> always < 0.75
    srch = Search(start=len(gears) - 1, floor=0, radius=rad, reward_default=dflt)
    left = s["W"]; E = T = 0.0; t_search = 0.0; ntr = 0
    def spend(p, wall):
        nonlocal left, E, T
        tr, er = interp(s["tr"], p), interp(s["er"], p)
        work = min(wall / tr, left); left -= work; E += work * er; T += work * tr
        return work * tr
    g = srch.want(); finished = True
    while g is not None:
        w = spend(pct[g], SETTLE_S + TRIAL_S); t_search += w; ntr += 1
        if left <= 1e-9: finished = False; break
        val = interp(s["tr"], pct[g]) * interp(s["er"], pct[g]) * (1 + rng.gauss(0, sigma))
        if rule == "rel100" and srch.reward_default is None:
            srch.reward_default = val          # first trial = 100 % gear
        g = srch.report(g, val)
    if finished:
        spend(pct[srch.result], 1e12)
    stored = pct[srch.result] if finished else (pct[min(sorted(srch.R), key=srch.R.get)] if srch.R else 100.0)
    best_static = min(s["tr"][c] * s["er"][c] for c in CAPS)
    edp = (E / s["W"]) * (T / s["W"])
    return dict(dEDP=100 * (edp - 1), gap=100 * (edp - best_static), trials=ntr, search_s=t_search, finished=finished,
                chosen=pct[srch.result] if finished else None, stored=stored, best_cap=min(CAPS, key=lambda c: s["tr"][c] * s["er"][c]))

def reuse_gap(s, p):
    """G6: a later run of a short shape holds the stored cap p from the first run (no search)."""
    edp = interp(s["tr"], p) * interp(s["er"], p)
    return 100 * (edp - min(s["tr"][c] * s["er"][c] for c in CAPS))

def main(seeds=100, sigma=0.03):
    data = load()
    print(f"SIMULATION ONLY: flydvfs_gs.golden on static sweeps, {seeds} seeds, sigma(5 s) = {sigma:.0%}")
    print(f"{'GPU':11s} {'rule':8s} {'best static':>11s} {'gs dEDP':>8s} {'gap pp':>7s} {'max gap':>7s} {'short gap':>9s} {'trials':>6s} {'search s':>8s} {'unfinished':>10s} {'G6 2nd-run gap (shapes < 60 s)':>30s}")
    rows = []
    for gpu in ("A100", "5090", "4070Ti", "RTXPRO6000"):
        shapes = sorted(k for k in data if k[0] == gpu)
        for rule in ("off", "rel100", "literal"):
            per = defaultdict(list)
            for k in shapes:
                rng = random.Random(hash((k, rule)) & 0xffff)
                for sd in range(seeds):
                    r = run(data[k], gpu, sigma, random.Random(sd * 7919 + hash(k[1]) % 1000), rule)
                    per[k].append(r)
            med = lambda f, ks=shapes: st.median(st.median(f(r) for r in per[k]) for k in ks)
            short = [k for k in shapes if data[k]["W"] < 100]
            best = st.median(100 * (min(data[k]["tr"][c] * data[k]["er"][c] for c in CAPS) - 1) for k in shapes)
            unf = sum(1 for k in shapes for r in per[k] if not r["finished"]) / (len(shapes) * seeds)
            row = dict(gpu=gpu, rule=rule, best_static=best, dEDP=med(lambda r: r["dEDP"]), gap=med(lambda r: r["gap"]),
                       maxgap=max(st.median(r["gap"] for r in per[k]) for k in shapes),
                       short_gap=med(lambda r: r["gap"], short) if short else float("nan"),
                       trials=med(lambda r: r["trials"]), search_s=med(lambda r: r["search_s"]), unfinished=unf)
            vs = [k for k in shapes if data[k]["W"] < 60]
            row["reuse_gap"] = st.median(st.median(reuse_gap(data[k], r["stored"]) for r in per[k]) for k in vs) if vs else float("nan")
            row["n_vshort"] = len(vs)
            rows.append(row)
            print(f"{gpu:11s} {rule:8s} {best:11.2f} {row['dEDP']:8.2f} {row['gap']:7.2f} {row['maxgap']:7.2f} {row['short_gap']:9.2f} {row['trials']:6.1f} {row['search_s']:8.1f} {unf:10.1%} {row['reuse_gap']:24.2f} (n={row['n_vshort']})")
    return rows

if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 100, float(sys.argv[2]) if len(sys.argv) > 2 else 0.03)
