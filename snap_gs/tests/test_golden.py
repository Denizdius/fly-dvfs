"""Offline unit tests for flydvfs_gs.golden (run: python3 snap_gs/tests/test_golden.py). No GPU, no NVML."""
import math, random, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from flydvfs_gs.golden import Search, radius_for
from gpoeo_reference import gpoeo_local_search

bad = 0
def check(name, cond):
    global bad
    print(("PASS " if cond else "FAIL ") + name)
    if not cond:
        bad += 1

def drive(f, n, start, floor=0, n_card=None, dflt=None):
    s = Search(start=start, floor=floor, radius=radius_for(n_card or n), reward_default=dflt)
    order = []
    g = s.want()
    while g is not None:
        order.append(g); g = s.report(g, f(g))
    return order, s.result, s

# 1) equivalence with the procedural GPOEO transcription on 5000 random cases
rng = random.Random(7); mism = 0; kinds = {}
for case in range(5000):
    n = rng.randint(20, 320); n_card = n + rng.randint(0, 200); floor = 0
    start = n - 1 if case % 2 == 0 else rng.randint(1, n - 1)      # top start (R1) or a local restart from a held gear
    kind = rng.choice(["convex", "noisy", "multi", "mono_up", "mono_down", "flat"])
    kinds[kind] = kinds.get(kind, 0) + 1
    m = rng.uniform(0, n - 1); a = rng.uniform(0.2, 3.0); noise = {}
    def f(g, kind=kind, m=m, a=a, n=n, noise=noise):
        x = g / (n - 1)
        if kind == "convex": v = 1 + a * (x - m / (n - 1)) ** 2
        elif kind == "noisy": v = (1 + a * (x - m / (n - 1)) ** 2) * (1 + noise.setdefault(g, rng.gauss(0, 0.03)))
        elif kind == "multi": v = 1 + 0.2 * math.sin(9 * x + a) + 0.3 * (x - 0.6) ** 2
        elif kind == "mono_up": v = 0.5 + x
        elif kind == "mono_down": v = 1.5 - x
        else: v = 1.0
        return max(v, 1e-6)
    cache = {}
    fc = lambda g: cache.setdefault(g, f(g))
    dflt = fc(start) if case % 3 else rng.uniform(0.5, 2.0)
    if case % 5 == 0: dflt = None
    o1, b1, _ = gpoeo_local_search(fc, n, floor, start, dflt if dflt is not None else 1e-12, NumGearsCard=n_card)
    o2, b2, _ = drive(fc, n, start, floor, n_card, dflt)
    if [int(x) for x in o1] != o2 or b1 != b2:
        mism += 1
        if mism < 4: print("  mismatch", case, kind, n, start, o1, o2, b1, b2)
check(f"event-driven search == GPOEO transcription on 5000 random cases {kinds} (mismatches {mism})", mism == 0)

# apl21-like grid: 301 supported clocks 180..2430 MHz (7.5 MHz steps); search range 60..100 % = 1458..2430 MHz
mhz = [round(180 + 7.5 * i) for i in range(301)]
gears = [c for c in mhz if c >= 0.6 * 2430 - 1e-9]
n = len(gears); R = radius_for(301)
pct = lambda g: 100 * gears[g] / 2430
check(f"apl21 grid: {n} gears in 60-100 %, radius {R} gears ({R*7.5:.0f} MHz = {100*R*7.5/2430:.1f} % of max)", n == 130 and R == 30)

# 2) convex EDP with the minimum at 80 % of max: result within the final interval (< 7 gears ~ 2.2 %)
f80 = lambda g: 1 + 2 * (pct(g) / 100 - 0.80) ** 2
order, best, s = drive(f80, n, n - 1, n_card=301)
check(f"convex min 80 %: chose {pct(best):.1f} % after {len(order)} trials {[round(pct(g),1) for g in order]}", abs(pct(best) - 80) < 2.5)
# 3) minimum below the floor (monotone): walk reaches the floor, result = floor
order, best, s = drive(lambda g: 0.5 + pct(g) / 100, n, n - 1, n_card=301)
check(f"monotone (min below floor): chose {pct(best):.1f} %, trials {len(order)}", best == 0)
# 4) minimum at 100 %: first walk step is not better -> bracket [walk gear, top], result 100 %
order, best, s = drive(lambda g: 2 - pct(g) / 100, n, n - 1, n_card=301)
check(f"min at 100 %: chose {pct(best):.1f} %, trials {len(order)} {[round(pct(g),1) for g in order]}", best == n - 1)
# 5) a gear >= 15 % better than the start moves pred (L1474-1477) and sets GearHigh to the old pred
fbig = lambda g: 1 + 4 * (pct(g) / 100 - 0.70) ** 2
order, best, s = drive(fbig, n, n - 1, n_card=301)
moves = [e for e in s.log if e[0] == "pred_move"]
check(f"deep minimum 70 %: pred moved {len(moves)}x {moves[:2]}, chose {pct(best):.1f} %", moves and abs(pct(best) - 70) < 2.5)
# 6) the 0.75 rule (when enabled with a denominator) stops the walk when reward/default < 0.75; inactive with None
fdeep = lambda g: 1 + 8 * (pct(g) / 100 - 0.62) ** 2
order, best, s = drive(fdeep, n, n - 1, n_card=301, dflt=fdeep(n - 1))
stops = [e for e in s.log if e[0] == "walk_end"]
check(f"0.75 rule enabled (denominator = 100 % reward): walk_end {stops}", stops and "0.75" in stops[0][3])
order, best, s = drive(fdeep, n, n - 1, n_card=301)
stops = [e for e in s.log if e[0] == "walk_end"]
check(f"0.75 rule inactive (None): walk_end {stops}, chose {pct(best):.1f} %", stops and "0.75" not in stops[0][3] and abs(pct(best) - 62) < 2.5)
# 7) golden loop: at most 6 new gears after the middle gear; stops when interval < 7 gears
for fn, nm in ((f80, "f80"), (fbig, "f70"), (lambda g: 1.0, "flat")):
    _, _, s = drive(fn, n, n - 1, n_card=301)
    gold = [e for e in s.log if e[0] == "measure" and e[1] == "golden"]
    last = [e for e in s.log if e[0] == "golden"]
    end_ok = (not last) or last[-1][3] - last[-1][1] < 7 or last[-1][4] == 6
    check(f"{nm}: golden tries {len(gold)} <= 6 and stop rule respected ({last[-1] if last else None})", len(gold) <= 6 and end_ok)
# 8) local restart from a held gear only searches downward (GPOEO Obj EDP: GearHighDone = True)
held = gears.index(min(gears, key=lambda c: abs(c - 0.80 * 2430)))
order, best, s = drive(lambda g: 1 + 2 * (pct(g) / 100 - 0.90) ** 2, n, held, n_card=301)
check(f"local restart from 80 % with new min at 90 %: never measures above the held gear (max {max(pct(g) for g in order):.1f} %), chose {pct(best):.1f} %",
      max(order) <= held)
# 9) the start gear is measured first and is the 100 % gear
order, _, _ = drive(f80, n, n - 1, n_card=301)
check("first trial = 100 % gear", order[0] == n - 1)
print("FAILED" if bad else "ALL PASS", bad)
sys.exit(1 if bad else 0)
