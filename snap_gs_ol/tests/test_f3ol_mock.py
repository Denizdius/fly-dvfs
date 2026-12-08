#!/usr/bin/env python3
"""f3ol on the mock GPU (no real GPU): python3 snap_gs_ol/tests/test_f3ol_mock.py   (about 3 min)
f3 in this package writes no correction; f3ol corrects decode trials only, the search holds the latest refitted scores, and any shape works."""
import json, os, subprocess, sys, tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
ROOT = Path(__file__).resolve().parents[2]; PKG = ROOT / "snap_gs_ol"; MOCK = ROOT / "snap_gs/tests/mock"
TMP = Path(tempfile.mkdtemp())


def run(tag, variant, shape="2B_longbench_b64_o500", coef=None, dur=150):
    o = TMP / tag; o.mkdir()
    env = dict(os.environ, PYTHONPATH=f"{PKG}:{MOCK}", MOCK_GPU_STATE=str(o / "state.json"), GS_VARIANT=variant, GS_KV_CACHE_BYTES="123456", PYTHONDONTWRITEBYTECODE="1")
    cmd = [sys.executable, "-m", "flydvfs_gs", "--out", str(o / "o"), "--max-mhz", "3150", "--shape", shape] + (["--lc-coef", str(coef)] if coef else []) \
        + ["--", sys.executable, str(MOCK / "fake_app_h7.py"), str(dur)]
    p = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=400)
    f = o / "o/gs_summary.json"
    return p.returncode, json.loads(f.read_text()) if f.exists() else None, p.stderr


sys.path.insert(0, str(PKG))
from flydvfs_gs.onlineload import factors
with ThreadPoolExecutor(3) as ex:
    R = {k: ex.submit(run, k, *v) for k, v in dict(f3=("f3",), ol=("f3ol",), ruler=("f3ol", "2B_ruler_b64_o128")).items()}
    R = {k: v.result() for k, v in R.items()}
for k, (rc, s, err) in R.items():
    assert rc == 0 and s, (k, rc, err[-2000:])
    P = s["phases"]["decode"]; D, F = P["trials"], s["phases"]["prefill"]["trials"]
    print(k, "decode", P["state"], P["held_pct"], len(D), "trials; prefill", len(F), "trials")
    assert len(D) >= 3 and s["kv_cache_bytes_pinned"] == "123456" and s["online_load_corr"] == (k != "f3") and not any("ol_fe" in x for x in F)
    if k == "f3":
        assert not any("ol_fe" in x for x in D) and not any("ol_trials" in i for i in P["searches"]); continue
    for i in P["searches"]:
        H = i.get("ol_trials", [])
        if not H: continue
        Z = factors(H, i["radius_gears"]); assert len(H) == sum(x["search_id"] == i["id"] for x in D)
        for (g, e, t, r, c), (fe, ft) in zip(H, Z):
            if [h[0] for h in H].count(g) == 1 and "measured" in i: assert abs(i["measured"][str(g)]["edp_per_tok"] / (e * t * fe * ft) - 1) < 1e-9
print("f3ol mock tests OK")
