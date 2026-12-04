"""Offline tests for the switchable gs variants f1 / f2 / f3 / f12 (Deniz t450u) and f2n (Deniz approved 2026-12-04). No GPU: golden.py logic + mock controller.
Run: python3 snap_gs/tests/test_gs_variants.py"""
import csv, json, math, os, random, subprocess, sys, tempfile
from pathlib import Path
HERE = Path(__file__).resolve().parent; ROOT = HERE.parent
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(HERE))
from flydvfs_gs.golden import Search, radius_for
from gpoeo_reference import gpoeo_local_search

bad = 0
def check(name, cond):
    global bad
    print(("PASS " if cond else "FAIL ") + name)
    if not cond:
        bad += 1

def drive(f, n, start, n_card=None, extra=0):
    s = Search(start=start, floor=0, radius=radius_for(n_card or n), extra_probe=extra)
    order = []
    g = s.want()
    while g is not None:
        order.append(g); g = s.report(g, f(g))
    return order, s.result, s

# des02-like grid: supported clocks 210..3150 MHz, 15 MHz steps; search range 60..100 % -> gears 1890..3150
card = list(range(210, 3151, 15)); gears = [c for c in card if c >= 0.6 * 3150 - 1e-9]
n = len(gears); NC = len(card); R = radius_for(NC)
pct = lambda g: 100 * gears[g] / 3150
check(f"des02 grid: {n} gears, radius {R} (first walk step {pct(n - 1 - R):.2f} %, two radii down {pct(n - 1 - 2 * R):.2f} %)", R == 19)

# 1) variants off (extra_probe=0) == GPOEO transcription, 5000 random cases (v3 walk, also used by f2n)
rng = random.Random(11); mism = 0
for case in range(5000):
    nn = rng.randint(20, 320); nc = nn + rng.randint(0, 200)
    start = nn - 1 if case % 2 == 0 else rng.randint(1, nn - 1)
    kind = rng.choice(["convex", "noisy", "mono_up", "mono_down", "flat"])
    m = rng.uniform(0, nn - 1); a = rng.uniform(0.2, 3.0); noise = {}
    def f(g, kind=kind, m=m, a=a, nn=nn, noise=noise):
        x = g / (nn - 1)
        if kind == "convex": v = 1 + a * (x - m / (nn - 1)) ** 2
        elif kind == "noisy": v = (1 + a * (x - m / (nn - 1)) ** 2) * (1 + noise.setdefault(g, rng.gauss(0, 0.05)))
        elif kind == "mono_up": v = 0.5 + x
        elif kind == "mono_down": v = 1.5 - x
        else: v = 1.0
        return max(v, 1e-6)
    cache = {}; fc = lambda g: cache.setdefault(g, f(g))
    o1, b1, _ = gpoeo_local_search(fc, nn, 0, start, 1e-12, NumGearsCard=nc)   # 0.75 rule inactive, as the controller (reward_default=None)
    o2, b2, _ = drive(fc, nn, start, nc, extra=0)
    if [int(x) for x in o1] != o2 or b1 != b2:
        mism += 1
check(f"variants off: event-driven search == GPOEO transcription on 5000 random cases (mismatches {mism})", mism == 0)

# 2) fix 1: des02-like cliff - the first walk step (~91 %) looks worse than 100 %, the gears below are much better
def cliff(g):
    p = pct(g)
    if p >= 99.9: return 1.0
    if p >= 88: return 1.10          # false "worse" band around 91 %
    return 1.0 - 0.30 * min(1.0, (88 - p) / 18)   # down to 0.70 near the floor
o0, b0, s0 = drive(cliff, n, n - 1, NC, extra=0)
o1, b1, s1 = drive(cliff, n, n - 1, NC, extra=1)
we0 = [e for e in s0.log if e[0] == "walk_end"]; pr1 = [e for e in s1.log if e[0] == "extra_probe"]
check(f"fix 1 off: walk stops at first step ({we0[0][3] if we0 else None}), result {pct(b0):.1f} %", we0 and we0[0][3] == "not better than pred" and pct(b0) >= 91)
probe_gears = [round(pct(e[1]), 2) for e in pr1]
nxt = pct(o1[2]) if len(o1) > 2 else None
check(f"fix 1 on: one extra probe logged at the stopped gear {probe_gears}, the next walk gear is one radius further down ({nxt:.2f} %), result {pct(b1):.1f} %",
      len(pr1) == 1 and o1[:2] == o0[:2] and abs(nxt - pct(n - 1 - 2 * R)) < 1e-6 and pct(b1) < 85)
# extra probe only once
o2, b2, s2 = drive(lambda g: 2 - pct(g) / 100 * 0.0, n, n - 1, NC, extra=1)   # flat: every lower gear is 'not better'
pr2 = [e for e in s2.log if e[0] == "extra_probe"]
walk2 = [e for e in s2.log if e[0] == "measure" and e[1] == "walk"]
check(f"fix 1 flat curve: extra probes {len(pr2)} (want 1), walk measurements {len(walk2)} (want 2)", len(pr2) == 1 and len(walk2) == 2)
# extra probe at the floor does nothing
small_floor_start = 2
o3, b3, s3 = drive(lambda g: 1.0 + g, 10, small_floor_start, 10, extra=1)
check("fix 1 at floor: terminates", b3 is not None)

# 3) mock controller runs: variant selection, fix 2 metric, fix 3 start
def run(variant, dur=45):
    out = Path(tempfile.mkdtemp(prefix="gs_var_")); stt = out / "state.json"
    env = dict(os.environ, PYTHONPATH=f"{ROOT}:{HERE / 'mock'}", MOCK_GPU_STATE=str(stt))
    env.pop("GS_VARIANT", None)
    if variant is not None:
        env["GS_VARIANT"] = variant
    cmd = [sys.executable, "-m", "flydvfs_gs", "--out", str(out / "o"), "--max-mhz", "3150", "--", sys.executable, str(HERE / "mock" / "fake_app_h7.py"), str(dur)]
    subprocess.run(cmd, env=env, cwd=ROOT, check=True, capture_output=True, timeout=dur + 90)
    o = out / "o"
    return json.load(open(o / "gs_summary.json")), list(csv.DictReader(open(o / "gs_decisions.csv")))

res = {}
for v in (None, "f1", "f2", "f3", "f12", "f2n"):
    d, dec = run(v)
    res[v] = (d, dec)
    P = d["phases"]["decode"]
    init = [s for s in P["searches"] if s["kind"] == "initial"]
    tr = P["trials"]
    print(f"     variant {v}: summary variant={d.get('variant')} decode start {init[0]['start_pct'] if init else None} % "
          f"trials {len(tr)} sustained={d.get('sustained_mhz')} start_pct={d.get('start_pct')}")

d0 = res[None][0]
check(f"no variant -> summary variant v3 ({d0.get('variant')})", d0.get("variant") == "v3")
for v in ("f1", "f2", "f3", "f12", "f2n"):
    check(f"GS_VARIANT={v} recorded in summary ({res[v][0].get('variant')})", res[v][0].get("variant") == v)
# fix 3: start gear near 90 % of sustained (mock sustained = 2865 MHz -> 2578.5 MHz -> nearest supported)
d3 = res["f3"][0]
init3 = [s for s in d3["phases"]["decode"]["searches"] if s["kind"] == "initial"]
init0 = [s for s in d0["phases"]["decode"]["searches"] if s["kind"] == "initial"]
check(f"fix 3 off: initial decode search starts at {init0[0]['start_pct']} %", init0[0]["start_pct"] == 100.0)
check(f"fix 3 on: sustained {d3.get('sustained_mhz')} MHz, initial decode search starts at {init3[0]['start_pct']} % (target {d3.get('start_target_mhz')} MHz)",
      init3[0]["start_pct"] < 100.0 and abs(init3[0]["start_mhz"] - 0.90 * d3["sustained_mhz"]) <= 15)
# fix 2: the search is fed EDP per step
t2 = res["f2"][0]["phases"]["decode"]["trials"]
ok2 = len(t2) > 0 and all("edp_per_step" in t for t in t2)
if ok2:
    s_id = t2[0]["search_id"]
    meas = [s for s in res["f2"][0]["phases"]["decode"]["searches"] if s["id"] == s_id][0].get("measured", {})
    diffs = []
    for t in t2:
        if t["search_id"] == s_id and str(t["gear"]) in meas:
            diffs.append(abs(meas[str(t["gear"])]["edp_per_tok"] / t["edp_per_step"] - 1))
    check(f"fix 2: search reward = trial EDP per step ({len(diffs)} checked, max rel diff {max(diffs) if diffs else None})", diffs and max(diffs) < 1e-6)
else:
    check("fix 2: trials carry edp_per_step", False)
def reward_vs(dv, field):
    """max relative difference between the search reward of each measured gear and the trial field, over the first search"""
    tr = dv["phases"]["decode"]["trials"]
    if not tr or not all(field in t for t in tr):
        return None, 0
    s_id = tr[0]["search_id"]
    meas = [s for s in dv["phases"]["decode"]["searches"] if s["id"] == s_id][0].get("measured", {})
    d = [abs(meas[str(t["gear"])]["edp_per_tok"] / t[field] - 1) for t in tr if t["search_id"] == s_id and str(t["gear"]) in meas]
    return (max(d) if d else None), len(d)
# v3: every trial logs edp_per_tok, edp_per_step, edp_norm; the search is still fed EDP per token
t0 = d0["phases"]["decode"]["trials"]
check("v3: trials log edp_per_tok, edp_per_step and edp_norm", len(t0) > 0 and all(all(k in t for k in ("edp_per_tok", "edp_per_step", "edp_norm")) for t in t0))
m0, k0 = reward_vs(d0, "edp_per_tok")
check(f"v3: search reward = trial EDP per token ({k0} checked, max rel diff {m0})", m0 is not None and m0 < 1e-6)
check("v3: edp_norm = (J/tok) x (s/step) on every trial", all(abs(t["edp_norm"] / (t["j_per_tok"] * t["s_per_step"]) - 1) < 1e-9 for t in t0))
# f2n: search reward = edp_norm, start at 100 %, no extra probe
dn = res["f2n"][0]
mn, kn = reward_vs(dn, "edp_norm")
check(f"f2n: search reward = trial edp_norm ({kn} checked, max rel diff {mn})", mn is not None and mn < 1e-6)
initn = [s for s in dn["phases"]["decode"]["searches"] if s["kind"] == "initial"]
check(f"f2n: initial decode search starts at {initn[0]['start_pct'] if initn else None} % (want 100)", bool(initn) and initn[0]["start_pct"] == 100.0)
check("f2n: no sustained-clock start (no f3)", dn.get("sustained_mhz") is None)
print("FAILED" if bad else "ALL PASS", bad)
sys.exit(1 if bad else 0)
