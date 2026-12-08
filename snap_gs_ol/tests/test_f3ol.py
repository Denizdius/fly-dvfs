#!/usr/bin/env python3
"""f3ol tests (no GPU, needs numpy), from the repo root: python3 snap_gs_ol/tests/test_f3ol.py
1 no correction (load_scale 0) = f3's own decisions in all 42 logged des02 f3 searches; 2 equal load = factor 1;
3 a made-up load drop that hides the best clock is removed; 4 final caps on the logged trials equal the offline study (method Am)."""
import csv, json, math, sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "snap_gs_ol"))
from flydvfs_gs.golden import Search, smooth_select
from flydvfs_gs.onlineload import factors
SHAPES = [f"alpaca_b{b}" for b in (8, 16, 32, 64, 128, 256)] + ["alpaca_b256_o2000"] + [f"longbench_b{b}" for b in (8, 16, 32, 64, 128, 256)] + ["longbench_b256_o2000"]
OFFLINE = dict(zip(SHAPES, [(76, 75, 73), (80, 80, 73), (68, 60, 65), (69, 60, 60), (73, 74, 73), (73, 76, 73), (75, 75, 75),
                            (73, 79, 73), (69, 64, 76), (73, 80, 73), (73, 73, 82), (78, 76, 75), (65, 81, 70), (73, 71, 64)]))
pct = lambda g: (1890 + 15 * g) / 31.5


def eq(a, b):
    if isinstance(a, (list, tuple)):
        return isinstance(b, (list, tuple)) and len(a) == len(b) and all(eq(x, y) for x, y in zip(a, b))
    return math.isclose(a, b, rel_tol=1e-9) if isinstance(a, float) and isinstance(b, float) else a == b


def search(H, scale, radius=19):
    """feeds trials in the logged order as the controller does: earlier scores are updated before the new one is reported"""
    S = Search(start=H[0][0], floor=0, radius=radius, reward_default=None)
    for i, h in enumerate(H):
        if S.want() != h[0]:
            return S, i
        F = factors(H[:i + 1], radius, scale)
        for x, (fe, ft) in zip(H[:i], F):
            S.ET[x[0]] = (x[1] * fe, x[2] * ft); S.R[x[0]] = x[1] * fe * x[2] * ft
        e, t = h[1] * F[-1][0], h[2] * F[-1][1]; S.report(h[0], e * t, e, t)
    S.want(); return S, len(H)


same = near = 0; far = []
for s in SHAPES:
    for r in (1, 2, 3):
        d = ROOT / f"gs_logs_des02_p1_rep{r}/f3/2B/{s}"; P = json.load(open(d / "gs_summary.json"))["phases"]["decode"]; I = P["searches"][0]
        row = next(csv.DictReader(open(d / "gs_decisions.csv"))); off = float(row["t"]) - float(row["t_rel"]); H = []
        S = [(float(x["t"]), float(x["ctx_sum"])) for x in csv.DictReader(open(d / "steps.csv")) if float(x["prefill_ratio"]) <= 0.1]
        for x in P["trials"]:
            if x["search_id"] == 1:
                q = [c for t, c in S if off + x["t_rel"] - x["wall_s"] <= t <= off + x["t_rel"]]; H.append((x["gear"], x["j_per_tok"], x["s_per_tok"], x["running_mean"], sum(q) / len(q)))
        Z, n = search(H, 0)
        assert n == len(H) and (Z.result == I["result_gear"] and eq([list(x) for x in Z.log], I["events"]) if "result_gear" in I else Z.result is None and Z.pending == I["pending_gear"]), (s, r)
        same += 1
        F = factors(H, 19); g, _ = smooth_select({h[0]: h[1] * f[0] for h, f in zip(H, F)}, {h[0]: h[2] * f[1] for h, f in zip(H, F)})
        g = g if g is not None else min(zip(H, F), key=lambda q: q[0][1] * q[0][2] * q[1][0] * q[1][1])[0][0]
        if abs(pct(g) - OFFLINE[s][r - 1]) <= 1.5: near += 1
        else: far.append((s, r, round(pct(g), 1), OFFLINE[s][r - 1]))
print(f"no correction: {same} of 42 f3 searches reproduced; offline caps within 1.5 points: {near} of 42", far); assert same == 42 and near >= 40
H = [(46 - 5 * i, 1 + .01 * i, 1 + .02 * i, 80.0, 5e4) for i in range(7)]; assert all(abs(a - 1) < 1e-12 and abs(b - 1) < 1e-12 for a, b in factors(H, 19))
assert factors(H[:2], 19) == [(1.0, 1.0)] * 2
true = lambda g: ((g - 25) / 60) ** 2                                   # best gear 25; load falls from 105 to 60 during the search
run = [105, 98, 90, 80, 72, 66, 62, 61, 60, 60, 60, 60, 60, 60]


def drive(scale):
    H = []; S = Search(start=46, floor=0, radius=19, reward_default=None)
    while (g := S.want()) is not None:
        r = run[len(H)]; y = math.exp(true(g) / 2) * (105 / r) ** .8; H.append((g, y, y, r, 1e5)); F = factors(H, 19, scale)
        for x, (fe, ft) in zip(H[:-1], F):
            S.ET[x[0]] = (x[1] * fe, x[2] * ft); S.R[x[0]] = x[1] * fe * x[2] * ft
        e, t = y * F[-1][0], y * F[-1][1]; S.report(g, e * t, e, t)
    return S.result


print("made-up load drop, best gear 25: f3 picks", drive(0), "f3ol picks", drive(1)); assert abs(drive(1) - 25) <= 5 and abs(drive(1) - 25) < abs(drive(0) - 25)
print("f3ol tests OK")
