"""Offline tests for the gs fixes approved by Deniz (t438u/t440u, 2026-12-04), no GPU:
  fix 1 summary reports the last finished search when a restart is unfinished at workload end ("restart unfinished")
  fix 2 drift monitor / restart on POWER ONLY (GPOEO PyEPOpt.py L693); running-count and tokens/s legs removed; Q7 disabled
  fix 3 local restart starts at the held cap (GPOEO L700-701); full restart (>= 0.5) at 100 % (no XGBoost = R1)
  fix 4 the held cap stays applied while a local restart searches
  fix 6 period refinement clamped to [0.5 s, 15 s]
Run: python3 tests/test_gs_fixes.py     (the mock runs take ~4 x 2 min)"""
import csv, json, os, subprocess, sys, tempfile
from pathlib import Path
import numpy as np
HERE = Path(__file__).resolve().parent; ROOT = HERE.parent
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(HERE)); sys.path.insert(0, str(HERE / "mock"))
bad = 0
def check(name, cond):
    global bad
    print(("PASS " if cond else "FAIL ") + name)
    if not cond: bad += 1

# --- fix 6: period refinement clamp ---
import flydvfs_gs.__main__ as M
from flydvfs_gs.__main__ import detect_period
t = np.arange(0, 60, 0.02)
Ts = []
for P in (0.5, 0.52, 0.55, 0.6, 14.0, 14.8, 15.0, 3.0, 7.3):
    x = 64 - 20 * ((t % P) / P)
    T, e = detect_period(t, x)
    if T is not None: Ts.append((P, round(T, 3)))
check(f"detected periods stay in [0.5, 15]: {Ts}", all(0.5 <= T <= 15.0 for _, T in Ts) and len(Ts) > 0)
# force the refinement to leave the range: a signal whose best candidate is 0.5 s
x = 64 - 20 * ((t % 0.5) / 0.5)
T, e = detect_period(t, x)
check(f"0.5 s sawtooth -> {T}", T is None or T >= 0.5)

def run(app, args):
    out = Path(tempfile.mkdtemp(prefix="gs_fix_")); st = out / "state.json"
    env = dict(os.environ, PYTHONPATH=f"{ROOT}:{HERE / 'mock'}", MOCK_GPU_STATE=str(st))
    cmd = [sys.executable, "-m", "flydvfs_gs", "--out", str(out / "o"), "--max-mhz", "3150", "--", sys.executable, str(HERE / "mock" / app)] + [str(a) for a in args]
    subprocess.run(cmd, env=env, cwd=ROOT, check=True, capture_output=True)
    o = out / "o"
    d = json.load(open(o / "gs_summary.json"))
    dec = list(csv.DictReader(open(o / "gs_decisions.csv")))
    return d, dec

def restarts(d, ph="decode"):
    return [s for s in d["phases"][ph]["searches"] if s["kind"] != "initial"]

if "--nomock" not in sys.argv:
    # --- fix 2: a batch (running-count) drop after the search held its cap must NOT restart (power unchanged) ---
    d, dec = run("fake_app_drift.py", [200, 120])
    rs = restarts(d)
    mon = d["phases"]["decode"]["monitor"]
    mx = {k: max((m["fluct_" + k] for m in mon), default=0) for k in ("power_w", "tok_per_s", "running")}
    check(f"batch 64 -> 24 while holding: restarts {len(rs)} (want 0); max fluctuation power {mx['power_w']:.3f}, tok/s {mx['tok_per_s']:.3f}, running {mx['running']:.3f}",
          len(rs) == 0 and (mx["running"] > 0.3 or mx["tok_per_s"] > 0.3))
    # --- fix 2/3/4: power +40 % after the cap is held -> local restart starting at the held cap, held cap applied meanwhile ---
    d, dec = run("fake_app_power.py", [260, 150, 1.4])
    P = d["phases"]["decode"]; rs = restarts(d)
    held_before = [s for s in P["searches"] if s["kind"] == "initial"]
    kinds = [(s["kind"], s["start_pct"]) for s in rs]
    check(f"power +40 % while holding -> restarts {kinds}", len(rs) >= 1 and rs[0]["kind"] == "local_restart")
    if rs:
        r = rs[0]
        # the held cap = result of the search that finished before the restart
        prev = [s for s in P["searches"] if s["id"] < r["id"] and s.get("result_pct") is not None]
        hp = prev[-1]["result_pct"] if prev else None
        check(f"local restart starts at the held cap: start {r['start_pct']} %, held {hp} %", hp is not None and abs(r["start_pct"] - hp) < 1e-6 and hp < 100.0)
        # fix 4: between the restart and the end, the applied gear never goes to 100 % before a trial needs it: the switch logged at the
        # restart must not be an upward jump to 100 %
        sw = [e for e in dec if e["event"] == "switch"]
        t_r = r["t_start"]
        near = [e for e in sw if abs(float(e["t_rel"]) - t_r) < 1.0]
        check(f"no switch to 100 % at the local restart (switches within 1 s: {[(e['pct_of_max'], e['detail'][:60]) for e in near]})",
              all(float(e["pct_of_max"]) < 100.0 for e in near))
    # --- fix 2/3: power x2.2 -> full restart from 100 % ---
    d, dec = run("fake_app_power.py", [260, 150, 4.0])
    rs = restarts(d)
    kinds = [(s["kind"], s["start_pct"]) for s in rs]
    check(f"power x4 while holding -> restarts {kinds}", len(rs) >= 1 and rs[0]["kind"] == "full_restart" and rs[0]["start_pct"] == 100.0)
    # --- fix 1: a restart unfinished at the end -> reported cap = last finished search, restart_unfinished true ---
    d, dec = run("fake_app_power.py", [175, 150, 1.4])
    P = d["phases"]["decode"]; rs = restarts(d)
    fin = [s for s in P["searches"] if s.get("result_pct") is not None]
    print(f"     state {P['state']}, restarts {[(s['kind'], s.get('unfinished')) for s in rs]}, finished results {[s['result_pct'] for s in fin]}, reported {P['best_measured_pct']}, restart_unfinished {P.get('restart_unfinished')}")
    if P["state"] == "search" and fin and rs:
        check(f"unfinished restart: reported {P['best_measured_pct']} == last finished {fin[-1]['result_pct']}, flag {P.get('restart_unfinished')}",
              P["best_measured_pct"] == fin[-1]["result_pct"] and P.get("restart_unfinished") is True)
    else:
        check("unfinished-restart scenario did not occur in the mock (see printed state)", False)
print("FAILED" if bad else "ALL PASS", bad)
sys.exit(1 if bad else 0)
