"""Offline tests for gs variants f135s / f135b / off (Deniz, 2026-12-06): fix 4 sustained ceiling, fix 5 stricter adaptive stop,
measurement-only arm. No GPU: mock controller runs (mock pynvml, natural clock 2865 MHz of 3150).
Run: python3 snap_gs/tests/test_gs_ceiling.py"""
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

def run(variant, dur=45):
    out = Path(tempfile.mkdtemp(prefix="gs_f135_")); stt = out / "state.json"
    env = dict(os.environ, PYTHONPATH=f"{ROOT}:{HERE / 'mock'}", MOCK_GPU_STATE=str(stt), GS_VARIANT=variant)
    cmd = [sys.executable, "-m", "flydvfs_gs", "--out", str(out / "o"), "--max-mhz", "3150", "--", sys.executable, str(HERE / "mock" / "fake_app_h7.py"), str(dur)]
    subprocess.run(cmd, env=env, cwd=ROOT, check=True, capture_output=True, timeout=dur + 90)
    o = out / "o"
    return json.load(open(o / "gs_summary.json")), list(csv.DictReader(open(o / "gs_decisions.csv")))

# 10) f135s / f135b (Deniz 2026-12-06): fix 4 sustained ceiling, fix 5 stricter adaptive stop
from flydvfs_gs.__main__ import run_cv
check("run_cv: steady running count -> 0", run_cv(dict(n=4, rsum=256.0, r2=4 * 64.0 ** 2)) == 0.0)
check("run_cv: draining 64 -> 48 -> CV > 2 %", run_cv(dict(n=2, rsum=112.0, r2=64.0 ** 2 + 48.0 ** 2)) > 0.02)
check("run_cv: empty accumulator never passes", run_cv(dict(n=0, rsum=0.0)) == float("inf"))
for v in ("f135", "f135s"):
    d, dec = run(v)
    su = d.get("sustained_mhz"); gm = d["gears_mhz"]
    tr = d["phases"]["decode"]["trials"] + d["phases"]["prefill"]["trials"]
    above = [t for t in tr if su and su <= t["mhz"] < 3150]
    print(f"     {v}: sustained {su} MHz, gears {len(gm)} (top below 100 % = {gm[-2]} MHz), trials in [sustained, 100 %) {len(above)}")
    if v == "f135s":
        check("f135s: grid keeps only gears below the sustained clock plus 100 %",
              d.get("sustained_ceiling") and gm[-1] == 3150 and all(c < su for c in gm[:-1]) and d.get("gears_dropped", 0) > 0)
        check("f135s: no trial at a gear between the sustained clock and 100 %", not above)
        check("f135s: start still 0.90 x sustained", abs(d["start_target_mhz"] - 0.9 * su) < 1 and d["start_pct"] < 100)
        check("f135s: ceiling logged", any(r["event"] == "ceiling" for r in dec))
    else:
        check("f135: grid unchanged (no ceiling)", not d.get("sustained_ceiling") and gm[-2] > su)
if os.environ.get("SKIP_SLOW") != "1":
    for v in ("f135a", "f135b"):
        d, dec = run(v, dur=90)
        P = d["phases"]["decode"]; tr = P["trials"]
        ad = [t for t in tr if t["window"] == "adaptive"]
        print(f"     {v}: decode trials {len(tr)}, adaptive {len(ad)}, min adaptive tokens {min((t['tokens'] for t in ad), default=None)}, held {P.get('held_pct')} %")
        if v == "f135b":
            check("f135b: adaptive trials exist and every one has >= 5000 tokens", ad and all(t["tokens"] >= 5000 for t in ad))
            check("f135b: adaptive trials had a steady running count (min == max in the mock)", all(t["running_min"] == t["running_max"] for t in ad))
            check("f135b: sustained ceiling also on", d.get("sustained_ceiling"))
# 11) off: measurement-only arm, no lock ever, no memory write
d, dec = run("off")
check(f"off: no clock switch ({d.get('switches')}), decode and prefill held at 100 %", d.get("switches") == 0 and not any(r["event"] == "switch" for r in dec))
check("off: no trials", not d["phases"]["decode"]["trials"] and not d["phases"]["prefill"]["trials"])
check("off: generation window measured", d.get("gen_window_s"))
print("FAILED" if bad else "ALL PASS", bad)
sys.exit(1 if bad else 0)
