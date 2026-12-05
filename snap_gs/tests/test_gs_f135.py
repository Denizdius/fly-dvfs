"""Offline tests for gs variants f13 / f135 / f13all (Deniz, 2026-12-05). No GPU: golden.py logic + mock controller.
f13  = f1 (one extra downward walk step) + f3 (start at 0.90 x sustained clock)
f135 = f13 + upward probe (code review #5) + review #6 (relative period grid) + #7 (settle check per step)
Run: python3 snap_gs/tests/test_gs_f135.py"""
import csv, json, os, random, subprocess, sys, tempfile
from pathlib import Path
HERE = Path(__file__).resolve().parent; ROOT = HERE.parent
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(HERE)); sys.path.insert(0, str(HERE / "mock"))   # mock pynvml
import numpy as np
from flydvfs_gs.golden import Search, radius_for
from flydvfs_gs.__main__ import detect_period
from gpoeo_reference import gpoeo_local_search

bad = 0
def check(name, cond):
    global bad
    print(("PASS " if cond else "FAIL ") + name)
    if not cond:
        bad += 1

def drive(f, start, radius, extra=0, ceil=None):
    s = Search(start=start, floor=0, radius=radius, extra_probe=extra, ceil=ceil)
    order = []
    g = s.want()
    while g is not None:
        order.append(g); g = s.report(g, f(g))
    return order, s.result, s

# des02-like grid: 3150 MHz max, 15 MHz steps, search range 60..100 %
card = list(range(210, 3151, 15)); gears = [c for c in card if c >= 0.6 * 3150 - 1e-9]
n = len(gears); TOP = n - 1; R = radius_for(len(card))
pct = lambda g: 100 * gears[g] / 3150
start82 = min(range(n), key=lambda i: abs(gears[i] - 0.82 * 3150))
bowl = lambda m: (lambda g: 1 + 2.0 * ((pct(g) - m) / 40) ** 2)

# 1) ceil=None is GPOEO: same as the transcription on 2000 random cases (also covered by test_golden / test_gs_variants)
rng = random.Random(5); mism = 0
for case in range(2000):
    nn = rng.randint(20, 320); nc = nn + rng.randint(0, 200)
    st_ = rng.randint(1, nn - 1); m = rng.uniform(0, nn - 1); a = rng.uniform(0.2, 3)
    f = lambda g, m=m, a=a, nn=nn: 1 + a * ((g - m) / (nn - 1)) ** 2 + 1e-9 * g
    s = Search(start=st_, floor=0, radius=radius_for(nc), smooth=False, ceil=None)
    g = s.want()
    while g is not None:
        g = s.report(g, f(g))
    o1, b1, _ = gpoeo_local_search(f, nn, 0, st_, 1e-12, NumGearsCard=nc)
    mism += (s.result != b1)
check(f"ceil=None equals the GPOEO transcription (2000 cases, {mism} mismatches)", mism == 0)

# 2) compute-bound: optimum at 95 % with the start at 82 % -> the upward probe walks up and the result lands above the start
order, res, s = drive(bowl(95), start82, R, extra=1, ceil=TOP)
check(f"compute-bound (opt 95 %): f135 from {pct(start82):.1f} % ends at {pct(res):.1f} % (> start), trials {len(order)}", pct(res) > 90)
order13, res13, _ = drive(bowl(95), start82, R, extra=1, ceil=None)
check(f"same load, f13 (no upward probe) is stuck at or below the start: {pct(res13):.1f} %", pct(res13) <= pct(start82) + 1e-9)
check("the upward walk never measures above 100 %", max(order) <= TOP)

# 3) memory-bound: optimum at 70 % -> one upward probe (not better), then the usual downward walk reaches the optimum
order, res, s = drive(bowl(70), start82, R, extra=1, ceil=TOP)
ups = [e for e in s.log if e[0] == "measure" and e[1] in ("up_probe", "up_walk")]
check(f"memory-bound (opt 70 %): one up probe ({len(ups)}), result {pct(res):.1f} %", len(ups) == 1 and abs(pct(res) - 70) < 6)
order13, res13, _ = drive(bowl(70), start82, R, extra=1, ceil=None)
check(f"memory-bound: f135 costs exactly one extra trial vs f13 ({len(order)} vs {len(order13)})", len(order) == len(order13) + 1)

# 4) start already at 100 %: no upward probe
order, res, s = drive(bowl(80), TOP, R, extra=1, ceil=TOP)
check("start at 100 %: no upward probe", not any(e[0] == "measure" and e[1].startswith("up") for e in s.log))

# 5) review #6: relative refinement grid hits short periods that the absolute 0.1 s grid biases
fs = 50.0
def saw(T, dur=20):
    t = np.arange(0, dur, 1 / fs); return t, (t % T) / T * 10
errs_old, errs_new = [], []
for T in (0.5, 0.6, 0.8, 1.3, 2.7):
    t, x = saw(T)
    o, _ = detect_period(t, x); nw, _ = detect_period(t, x, relative_grid=True)
    if o and nw:
        errs_old.append(abs(o / T - 1)); errs_new.append(abs(nw / T - 1))
print(f"     period error old grid {[round(e, 3) for e in errs_old]} new grid {[round(e, 3) for e in errs_new]}")
# short periods (0.5-0.8 s) are where the old grid is biased; on longer periods both grids are within ~3 %
check(f"review #6: closer on the short periods and on average (mean {np.mean(errs_old):.3f} -> {np.mean(errs_new):.3f})",
      len(errs_new) == 5 and all(b <= a + 1e-9 for a, b in zip(errs_old[:3], errs_new[:3])) and sum(errs_new) < sum(errs_old)
      and max(errs_new) < 0.03)

# 6) mock controller runs: variant recorded, f3 start, upward probe logged only for f135
def run(variant, dur=45):
    out = Path(tempfile.mkdtemp(prefix="gs_f135_")); stt = out / "state.json"
    env = dict(os.environ, PYTHONPATH=f"{ROOT}:{HERE / 'mock'}", MOCK_GPU_STATE=str(stt), GS_VARIANT=variant)
    cmd = [sys.executable, "-m", "flydvfs_gs", "--out", str(out / "o"), "--max-mhz", "3150", "--", sys.executable, str(HERE / "mock" / "fake_app_h7.py"), str(dur)]
    subprocess.run(cmd, env=env, cwd=ROOT, check=True, capture_output=True, timeout=dur + 90)
    o = out / "o"
    return json.load(open(o / "gs_summary.json")), list(csv.DictReader(open(o / "gs_decisions.csv")))

for v in ("f13", "f135"):
    d, dec = run(v)
    init = [s for s in d["phases"]["decode"]["searches"] if s["kind"] == "initial"]
    check(f"{v}: recorded in summary ({d.get('variant')}), decode starts at {init[0]['start_pct'] if init else None} % (sustained {d.get('sustained_mhz')})",
          d.get("variant") == v and init and init[0]["start_pct"] < 100.0)
    tr = d["phases"]["decode"]["trials"]
    above = [t for t in tr if t.get("search_id") == init[0]["id"] and float(t["gear"]) > init[0]["start_gear"]]
    print(f"     {v}: decode trials {len(tr)}, first-search trials above the start gear {len(above)}, held {d['phases']['decode'].get('held_pct')} %")
    if v == "f13":
        check("f13: the initial search never measures above its start", not above)
    else:
        check("f135: the initial search measures one gear above its start (upward probe)", len(above) >= 1)
# 7) f13all, code review #3 noise floor: a lower gear only 2 % worse (inside the 3 % tie band) no longer ends the walk
s1 = Search(start=start82, floor=0, radius=R, tie=0.03); g = s1.want()
f_bad = lambda g: (bowl(70)(start82) * 1.02) if g == start82 - R else bowl(70)(g)   # first step down looks 2 % worse than the start
o1 = []
while g is not None:
    o1.append(g); g = s1.report(g, f_bad(g))
s2 = Search(start=start82, floor=0, radius=R, tie=0.0); g = s2.want(); o2 = []
while g is not None:
    o2.append(g); g = s2.report(g, f_bad(g))
check(f"#3 noise floor: a 2 % 'worse' first step ends the GPOEO walk at {pct(s2.result):.1f} %, with tie 3 % the walk goes on to {pct(s1.result):.1f} %",
      pct(s1.result) < pct(s2.result) - 3)
check("#3 tie=0 is GPOEO (covered by the 2000-case check above)", mism == 0)

# 8) f13all, code review #4: the batch drops 64 -> 24 at 120 s (fake_app_drift). f135 may restart; f13all must not.
def run_app(variant, app, args):
    out = Path(tempfile.mkdtemp(prefix="gs_f13all_")); stt = out / "state.json"
    env = dict(os.environ, PYTHONPATH=f"{ROOT}:{HERE / 'mock'}", MOCK_GPU_STATE=str(stt), GS_VARIANT=variant)
    cmd = [sys.executable, "-m", "flydvfs_gs", "--out", str(out / "o"), "--max-mhz", "3150", "--", sys.executable, str(HERE / "mock" / app)] + [str(x) for x in args]
    subprocess.run(cmd, env=env, cwd=ROOT, check=True, capture_output=True, timeout=float(args[0]) + 120)
    return json.load(open(out / "o" / "gs_summary.json"))
if os.environ.get("SKIP_SLOW") != "1":
    res = {}
    for v in ("f135", "f13all"):
        d = run_app(v, "fake_app_drift.py", [200, 120])
        P = d["phases"]["decode"]
        rs = [x for x in P["searches"] if x["kind"] != "initial"]
        sk = [m for m in P.get("monitor", []) if m.get("skipped")]
        res[v] = (len(rs), len(sk))
        print(f"     {v}: variant {d.get('variant')}, restarts {len(rs)}, drain windows skipped {len(sk)}, held {P.get('held_pct')} %")
    check(f"#4 drift reset: f13all does not restart when the batch drains (restarts f135 {res['f135'][0]}, f13all {res['f13all'][0]})",
          res["f13all"][0] == 0 and res["f13all"][1] > 0)
# 9) f135a adaptive decode trials: shorter decode trials (>= 1 s), never longer than f135's, prefill windows unchanged
if os.environ.get("SKIP_SLOW") != "1":
    out = {}
    for v in ("f135", "f135a"):
        d, dec = run(v, dur=90)
        P = d["phases"]["decode"]; tr = P["trials"]
        ini = [x for x in P["searches"] if x["kind"] == "initial"]
        dur0 = ini[0].get("duration_s") if ini else None
        out[v] = (tr, dur0, P.get("held_pct"), d["phases"]["prefill"]["trials"])
        print(f"     {v}: decode trials {len(tr)}, windows {sorted(set(t['window'] for t in tr))}, median trial {sorted(t['dt_s'] for t in tr)[len(tr) // 2] if tr else None} s, "
              f"first search {dur0} s, held {P.get('held_pct')} %")
    ta = out["f135a"][0]
    check("f135a: decode trials close adaptively after >= 1 s", ta and any(t["window"] == "adaptive" for t in ta) and all(t["dt_s"] >= 0.99 for t in ta if t["window"] == "adaptive"))
    check("f135a: no decode trial longer than f135's longest", ta and max(t["dt_s"] for t in ta) <= max(t["dt_s"] for t in out["f135"][0]) + 0.5)
    check(f"f135a: the first decode search finishes sooner ({out['f135a'][1]} s vs {out['f135'][1]} s)",
          out["f135a"][1] is not None and (out["f135"][1] is None or out["f135a"][1] < out["f135"][1]))
    check("f135a: prefill trials keep their fixed / whole-wave windows", all(t["window"] != "adaptive" for t in out["f135a"][3]))
print("FAILED" if bad else "ALL PASS", bad)
sys.exit(1 if bad else 0)
