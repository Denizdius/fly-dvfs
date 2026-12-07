#!/usr/bin/env python3
"""f135sol / f135bol (f135s / f135b + f3ol's online load correction) on the mock GPU, no real GPU (about 3 min):
python3 snap_gs/tests/test_gs_ol_variants.py
Checks: onlineload.py is byte-identical to snap_gs_ol's (same fit as f3ol); f135s writes no correction; the ol variants correct
decode trials only, keep the f135s ceiling, and the search holds the refitted scores (as test_f3ol_mock.py checks for f3ol);
the KV pin in the hook is honoured (GS_KV_CACHE_BYTES), so campaign_gs_ol.sh's kv_check works with GS_PKG=snap_gs."""
import json, os, subprocess, sys, tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
ROOT = Path(__file__).resolve().parents[2]; PKG = ROOT / "snap_gs"; MOCK = PKG / "tests/mock"
TMP = Path(tempfile.mkdtemp())
assert (PKG / "flydvfs_gs/onlineload.py").read_bytes() == (ROOT / "snap_gs_ol/flydvfs_gs/onlineload.py").read_bytes(), "onlineload.py differs from f3ol's"
assert (PKG / "flydvfs_gs/hook/sitecustomize.py").read_bytes() == (ROOT / "snap_gs_ol/flydvfs_gs/hook/sitecustomize.py").read_bytes(), "hook differs from f3ol's"


def run(tag, variant, dur=150):
    o = TMP / tag; o.mkdir()
    env = dict(os.environ, PYTHONPATH=f"{PKG}:{MOCK}", MOCK_GPU_STATE=str(o / "state.json"), GS_VARIANT=variant, PYTHONDONTWRITEBYTECODE="1")
    cmd = [sys.executable, "-m", "flydvfs_gs", "--out", str(o / "o"), "--max-mhz", "3150", "--shape", "2B_longbench_b64_o500",
           "--", sys.executable, str(MOCK / "fake_app_h7.py"), str(dur)]
    p = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=400)
    f = o / "o/gs_summary.json"
    return p.returncode, json.loads(f.read_text()) if f.exists() else None, p.stderr


sys.path.insert(0, str(PKG))
from flydvfs_gs.onlineload import factors
with ThreadPoolExecutor(3) as ex:
    R = {k: ex.submit(run, k, k) for k in ("f135s", "f135sol", "f135bol")}
    R = {k: v.result() for k, v in R.items()}
for k, (rc, s, err) in R.items():
    assert rc == 0 and s, (k, rc, err[-2000:])
    P = s["phases"]["decode"]; D, F = P["trials"], s["phases"]["prefill"]["trials"]
    print(k, "decode", P["state"], P["held_pct"], len(D), "trials; prefill", len(F), "trials; sustained", s.get("sustained_mhz"))
    ol = k != "f135s"
    assert len(D) >= 3 and s["online_load_corr"] == ol and not any("ol_fe" in x for x in F)
    assert s.get("sustained_ceiling") and all(c < s["sustained_mhz"] for c in s["gears_mhz"][:-1]), k   # f135s ceiling kept
    if not ol:
        assert not any("ol_fe" in x for x in D) and not any("ol_trials" in i for i in P["searches"]); continue
    assert any("ol_fe" in x for x in D)
    for i in P["searches"]:
        H = i.get("ol_trials", [])
        if not H: continue
        Z = factors(H, i["radius_gears"]); assert len(H) == sum(x["search_id"] == i["id"] for x in D)
        for (g, e, t, r, c), (fe, ft) in zip(H, Z):
            if [h[0] for h in H].count(g) == 1 and "measured" in i: assert abs(i["measured"][str(g)]["edp_per_tok"] / (e * t * fe * ft) - 1) < 1e-9
# KV pin: the hook prints the pinned size when vLLM's LLM class is imported (fake vllm module)
d = TMP / "kv"; (d / "vllm/entrypoints").mkdir(parents=True)
(d / "vllm/__init__.py").write_text(""); (d / "vllm/entrypoints/__init__.py").write_text("")
(d / "vllm/entrypoints/llm.py").write_text("class LLM:\n    def __init__(self, **kw):\n        print('kv', kw.get('kv_cache_memory_bytes'))\n")
p = subprocess.run([sys.executable, "-c", "from vllm.entrypoints.llm import LLM; LLM()"], capture_output=True, text=True,
                   env=dict(os.environ, PYTHONPATH=f"{PKG / 'flydvfs_gs/hook'}:{d}", FLYDVFS_HOOK_SOCK="/tmp/none", GS_KV_CACHE_BYTES="123456"))
assert "kv 123456" in p.stdout, (p.stdout, p.stderr)
print("f135sol / f135bol mock tests OK")
