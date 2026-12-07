#!/usr/bin/env python3
"""Decode start of f3ol (no real GPU): python3 snap_gs_ol/tests/test_decstart.py   (about 2 min)
1 rule and clock collector; 2 mock GPU that is power limited in prefill: f3 starts and stays at the floor, f3ol starts at 0.90 x the decode clock
and prefill keeps the low cap meanwhile; 3 without the power limit f3ol starts exactly like f3 and does not wait."""
import csv, json, os, subprocess, sys, tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
ROOT = Path(__file__).resolve().parents[2]; PKG = ROOT / "snap_gs_ol"; MOCK = PKG / "tests/mock_pl"; TMP = Path(tempfile.mkdtemp())
sys.path.insert(0, str(PKG))
from flydvfs_gs.decstart import DecodeClock, needs_own_clock, prefill_share
S = [(0.0, True), (1.0, False)]
assert prefill_share(S, [0.1, 0.5, 0.9, 1.2]) == 0.75 and prefill_share([], [1.0]) == 0.0 and prefill_share(S, []) == 0.0
assert needs_own_clock(0.9, 0, 35, 9) and not needs_own_clock(0.5, 0, 35, 9) and not needs_own_clock(0.9, 26, 35, 9)
c = DecodeClock(1.5, 10, 0.3); c.step(0, 1.0, True, [1000] * 10); c.step(1.0, 0.2, False, [1000] * 2); assert c.time == 0 and c.clock(True) is None
for i in range(16): c.step(1.31 + 0.1 * i, 0.1, False, [1600])
assert c.clock() == 1600
c = DecodeClock(1.5, 10, 0.3); c.step(0, 1.0, False, [1600] * 10); assert c.clock() is None and c.clock(True) == 1600


def run(tag, variant, npf):
    o = TMP / tag; o.mkdir()
    env = dict(os.environ, PYTHONPATH=f"{PKG}:{MOCK}", MOCK_GPU_STATE=str(o / "state.json"), GS_VARIANT=variant, PYTHONDONTWRITEBYTECODE="1")
    p = subprocess.run([sys.executable, "-m", "flydvfs_gs", "--out", str(o / "o"), "--max-mhz", "3150", "--shape", "x", "--", sys.executable, str(MOCK / "fake_app_pl.py"), "90", str(npf)], env=env, capture_output=True, text=True, timeout=300)
    assert p.returncode == 0, p.stderr[-2000:]
    return json.loads((o / "o/gs_summary.json").read_text()), list(csv.DictReader(open(o / "o/gs_decisions.csv")))


J = dict(f3_lim=("f3", 1950), ol_lim=("f3ol", 1950), f3_free=("f3", 2850), ol_free=("f3ol", 2850))
with ThreadPoolExecutor(4) as ex: R = {k: v.result() for k, v in {k: ex.submit(run, k, *v) for k, v in J.items()}.items()}
D = {k: s["phases"]["decode"] for k, (s, _) in R.items()}
for k, (s, e) in R.items(): print(k, "window", s["sustained_mhz"], "decode search starts", D[k]["searches"][0]["start_pct"], D[k]["state"], "best", D[k]["best_measured_pct"], D[k]["n_trials"], "trials, wait", s.get("decode_start_wait_s"))
assert D["f3_lim"]["searches"][0]["start_gear"] == 0 and D["f3_lim"]["best_measured_gear"] == 0 and "decode_start_own" not in R["f3_lim"][0]
s, e = R["ol_lim"]; assert s["decode_start_own"] and s["decode_sustained_mhz"] == 2865 and abs(D["ol_lim"]["searches"][0]["start_mhz"] - 0.9 * 2865) <= 15 and s["decode_start_wait_s"] < 10 and abs(D["ol_lim"]["best_measured_pct"] - 74) <= 6
sw = [x for x in e if x["event"] == "switch"]; assert sw[0]["gear"] == "0" and sw[1]["pct_of_max"] == "100.0", sw[:2]      # prefill capped during the wait, decode uncapped
s, e = R["ol_free"]; assert s["decode_start_own"] is False and not any(x["event"].startswith("decode_start") for x in e) and s["start_gear"] == D["ol_free"]["searches"][0]["start_gear"] == D["f3_free"]["searches"][0]["start_gear"]
print("decode start tests OK")
