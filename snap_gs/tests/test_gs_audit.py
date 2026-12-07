"""Offline tests for the audit fixes (2026-12-07). No GPU: mock pynvml.
1) start clock: with a prefill-heavy start (mock prefill at 1800 MHz, decode 2865) f3/f135s/f135b measure the decode clock.
2) reuse: f135s/f135b with a stored cap at or above the sustained clock hold 100 % instead of crashing; a lower cap is kept.
3) h5: the same start-clock rule.
Run: python3 snap_gs/tests/test_gs_audit.py"""
import json, os, subprocess, sys, tempfile
from pathlib import Path
HERE = Path(__file__).resolve().parent; ROOT = HERE.parent
bad = 0
def check(name, cond):
    global bad
    print(("PASS " if cond else "FAIL ") + name)
    bad += 0 if cond else 1

def run(variant, app, dur, mem=None):
    d = Path(tempfile.mkdtemp(prefix="gs_audit_"))
    env = dict(os.environ, PYTHONPATH=f"{ROOT}:{HERE / 'mock'}", MOCK_GPU_STATE=str(d / "st.json"), GS_VARIANT=variant)
    cmd = [sys.executable, "-m", "flydvfs_gs", "--out", str(d / "o"), "--max-mhz", "3150"]
    if mem is not None:
        (d / "mem.json").write_text(json.dumps({"S": mem})); cmd += ["--shape", "S", "--memory", str(d / "mem.json")]
    r = subprocess.run(cmd + ["--", sys.executable, str(HERE / "mock" / app), str(dur)], env=env, cwd=ROOT, capture_output=True, timeout=dur + 90)
    s = d / "o" / "gs_summary.json"
    return r.returncode, (json.load(open(s)) if s.exists() else None)

for v in ("f3", "f135s"):
    rc, d = run(v, "fake_app_pfstart.py", 15)
    check(f"{v}: prefill-heavy start -> sustained = decode clock 2865 (all-busy median {d and d.get('busy_median_mhz')})",
          rc == 0 and d["sustained_mhz"] == 2865 and d["sustained_source"].startswith("decode"))
for v in ("f135s", "f135b"):
    for cap, want in ((3150, 3150), (3000, 3150), (2500, 2505)):
        rc, d = run(v, "fake_app_h7.py", 12, dict(gen_window_s=30, max_ref_mhz=3150, decode_mhz=cap))
        got = d and d["phases"]["decode"]["held_mhz"]
        check(f"{v}: reuse of stored {cap} MHz -> exit 0, holds {want} (got {got})", rc == 0 and d["reuse"] and got == want)
# 3) h5 uses the same start-clock rule (snap_h5 next to snap_gs)
H5 = ROOT.parent / "snap_h5"
if H5.exists():
    d = Path(tempfile.mkdtemp(prefix="h5_audit_"))
    env = dict(os.environ, PYTHONPATH=f"{H5}:{HERE / 'mock'}", MOCK_GPU_STATE=str(d / "st.json"))
    r = subprocess.run([sys.executable, "-m", "flydvfs_h5", "--out", str(d / "o"), "--", sys.executable, str(HERE / "mock" / "fake_app_pfstart.py"), "15"],
                       env=env, cwd=H5, capture_output=True, timeout=120)
    h = json.load(open(d / "o" / "h5_summary.json")) if (d / "o" / "h5_summary.json").exists() else {}
    check(f"h5: prefill-heavy start -> sustained = decode clock 2865 (got {h.get('sustained_mhz')}, all-busy {h.get('busy_median_mhz')})",
          r.returncode == 0 and h.get("sustained_mhz") == 2865)
print("ALL PASS" if not bad else f"{bad} FAILED")
sys.exit(1 if bad else 0)
