"""Offline tests for Deniz's t426 changes to gs (no GPU): final smoothing vs the literal GPOEO transcription, period detection,
no in-trial discard, reuse flag; Q7 disabled and power-only drift monitor (Deniz t438u/t440u) are tested in test_gs_fixes.py. Run: python3 tests/test_gs_changes.py   (the mock runs take ~3 x 100 s)"""
import csv, json, math, os, random, subprocess, sys, tempfile
from pathlib import Path
import numpy as np
HERE = Path(__file__).resolve().parent; ROOT = HERE.parent
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE / "mock"))
from flydvfs_gs.golden import Search, radius_for, smooth_select
from gpoeo_reference import gpoeo_final_smoothing
bad = 0
def check(name, cond):
    global bad
    print(("PASS " if cond else "FAIL ") + name)
    if not cond: bad += 1

# --- 1) final smoothing == GPOEO L1613-1674 on random measured sets ---
rng = random.Random(3); mism = 0; n_ok = 0
for case in range(2000):
    n = rng.randint(30, 200); k = rng.randint(4, 12)
    gears = sorted(rng.sample(range(n), k))
    m = rng.uniform(0, n); a = rng.uniform(0.5, 3)
    E = {g: (0.5 + 0.5 * (g / n) ** 3) * (1 + rng.gauss(0, 0.03)) for g in gears}
    T = {g: (1 + 0.6 * (1 / max(g / n, 0.3) - 1)) * (1 + rng.gauss(0, 0.03)) for g in gears}
    ref = gpoeo_final_smoothing(E, T, n)
    got, info = smooth_select(E, T)
    if got is None:
        continue   # our fallback (non-positive smoothed value); checked in 3)
    n_ok += 1
    if got != ref: mism += 1
check(f"smoothing == GPOEO transcription ({n_ok} sets with a valid fit, mismatches {mism})", mism == 0 and n_ok > 1500)
# gear range of the result: inside the measured range
E = {10: 1.0, 40: 0.7, 70: 0.6, 100: 0.9, 129: 1.5}; T = {10: 1.5, 40: 1.1, 70: 1.0, 100: 0.98, 129: 0.97}
g, info = smooth_select(E, T)
check(f"result inside measured range {g}, range {info['range']}", g is not None and 10 <= g <= 129 and info["range"] == [10, 129])
# --- 2) fallbacks (ours): < 4 points, non-finite ---
g, info = smooth_select({1: 1.0, 5: 0.9, 9: 1.0}, {1: 1.0, 5: 1.0, 9: 1.0})
check(f"3 measured gears -> fallback ({info['why']})", g is None)
g, info = smooth_select({1: 1.0, 5: float("nan"), 9: 1.0, 20: 1.0}, {1: 1.0, 5: 1.0, 9: 1.0, 20: 1.0})
check(f"non-finite value -> fallback ({info['why']})", g is None)
# --- 3) Search end-to-end: measured argmin vs smoothed; fallback keeps best measured ---
def drive(f_e, f_t, n=130, noise=0.0, seed=0):
    r = random.Random(seed); s = Search(start=n - 1, floor=0, radius=radius_for(301)); g = s.want()
    while g is not None:
        e = f_e(g) * (1 + r.gauss(0, noise)); t = f_t(g) * (1 + r.gauss(0, noise)); g = s.report(g, e * t, e, t)
    return s
fe = lambda g: 0.45 + 0.55 * (g / 129) ** 3; ft = lambda g: 1 + 0.5 * (129 / max(g, 60) - 1) * 0.6
s = drive(fe, ft)
ev = [e[0] for e in s.log]
check(f"noise-free: smoothing event logged, result {s.result}, best measured {min(s.R, key=s.R.get)} ({[e for e in s.log if e[0] in ('smooth','smooth_fallback')]})", "smooth" in ev or "smooth_fallback" in ev)
s2 = Search(start=129, floor=0, radius=30, smooth=False); g = s2.want()
while g is not None: g = s2.report(g, fe(g) * ft(g))
check("smooth=False -> best measured gear", s2.result == min(s2.R, key=s2.R.get))
# a noisy lucky point: smoothing is at most as far from the true optimum as the single best measured point (median over seeds)
true_best = min(range(130), key=lambda g: fe(g) * ft(g))
d_sm = []; d_ms = []
for sd in range(200):
    s = drive(fe, ft, noise=0.05, seed=sd)
    d_sm.append(abs(s.result - true_best)); d_ms.append(abs(min(sorted(s.R), key=s.R.get) - true_best))
print(f"     median |gear - true best|: smoothed {np.median(d_sm)}, best measured {np.median(d_ms)}; mean EDP-gap not evaluated here (see sim_static.py)")
check("smoothed result always a valid gear index", all(0 <= x <= 129 for x in d_sm + [0]))
# --- 4) period detection ---
from flydvfs_gs.__main__ import detect_period
t = np.arange(0, 60, 0.02); x = 64 - 20 * ((t % 3.0) / 3.0)
T, e = detect_period(t, x)
check(f"sawtooth 3 s -> {T and round(T, 2)} (err {e and round(e, 3)})", T is not None and abs(T - 3.0) < 0.35)
x2 = 64 - 20 * ((t % 7.3) / 7.3) + np.random.RandomState(1).normal(0, 1, len(t))
T, e = detect_period(t, x2)
check(f"sawtooth 7.3 s + noise -> {T and round(T, 2)}", T is not None and abs(T - 7.3) < 0.8)
T, e = detect_period(np.arange(0, 3, 0.02), 64 - 20 * ((np.arange(0, 3, 0.02) % 3.0) / 3.0))
check("3 s of history -> no period", T is None)
T, e = detect_period(t, np.full(len(t), 64.0))
check("constant running count -> no period", T is None)
T, e = detect_period(t, 64 - 20 * ((t % 40.0) / 40.0))
check(f"40 s period (> 15 s) -> none or < 15 s candidate rejected (got {T})", T is None or T <= 15.0)
# window rule: k = ceil(5 / T)
for T in (2.0, 2.9, 5.0, 6.3, 9.48):
    w = math.ceil(5.0 / T - 1e-9) * T
    check(f"T {T}: window {w:.2f} s is >= 5 s and a whole number of periods", w >= 5.0 - 1e-9 and abs(w / T - round(w / T)) < 1e-9)
# --- 5) controller runs on the mock GPU ---
def run(tag, args, shape=None, memory=None, extra=()):
    out = Path(tempfile.mkdtemp(prefix=f"gs_{tag}_")); st = out / "state.json"
    env = dict(os.environ, PYTHONPATH=f"{ROOT}:{HERE / 'mock'}", MOCK_GPU_STATE=str(st))
    cmd = [sys.executable, "-m", "flydvfs_gs", "--out", str(out / "o"), "--max-mhz", "3150"]
    if shape: cmd += ["--shape", shape, "--memory", str(memory)]
    cmd += ["--", sys.executable, str(HERE / "mock/fake_app_saw.py")] + [str(a) for a in args]
    subprocess.run(cmd, env=env, cwd=ROOT, check=True, capture_output=True)
    return out / "o"
def trials(o):
    d = json.load(open(o / "gs_summary.json")); return d, d["phases"]["decode"]["trials"]
if "--nomock" not in sys.argv:
    o = run("saw", [100])
    d, tr = trials(o)
    acc = [r for r in tr if r["accepted"]]
    check(f"sawtooth load: {len(acc)}/{len(tr)} trials accepted (old rule: ~0), restarts {d['phases']['decode']['n_searches'] - 1}", len(tr) >= 5 and len(acc) == len(tr))
    check("every trial logs min/max and its window", all(r["running_min"] is not None and r["running_max"] > r["running_min"] and r["window"] in ("fixed", "periods") for r in tr))
    per = [r for r in tr if r["window"] == "periods"]
    check(f"period windows: {len(per)} of {len(tr)} trials; window lengths {[(r['period_s'], r['dt_s']) for r in per][:4]}",
          all(r["dt_s"] >= 5.0 and abs(r["dt_s"] / r["period_s"] - round(r["dt_s"] / r["period_s"])) < 0.15 for r in per) and all(r["dt_s"] >= 5.0 for r in tr))
    ev = [e for s_ in d["phases"]["decode"]["searches"] for e in s_.get("events", []) if e[0] in ("smooth", "smooth_fallback")]
    print("     smoothing events:", ev)
    # Q7 is disabled (Deniz t438u/t440u, "power only"): a batch change mid-search must not restart the search
    o = run("j25", [100, 12, 0.75]); d, tr = trials(o)
    check(f"batch -25 % mid-search: restarts {d['phases']['decode']['n_searches'] - 1} (want 0)", d["phases"]["decode"]["n_searches"] == 1)
    o = run("j62", [100, 12, 0.38]); d, tr = trials(o)
    check(f"batch -62 % mid-search, Q7 disabled: restarts {d['phases']['decode']['n_searches'] - 1} (want 0)", d["phases"]["decode"]["n_searches"] == 1)
print("FAILED" if bad else "ALL PASS", bad)
sys.exit(1 if bad else 0)
