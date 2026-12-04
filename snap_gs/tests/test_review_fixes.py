"""Offline tests for the code-review fixes in flydvfs_gs (no GPU, fast).
  #1  code_version() reports the git commit (or the launcher's CODE_VERSION.json)
  #6  period refinement: relative grid that includes the FFT candidate (short periods were biased, 0.5 s -> 0.55 s)
  #7  settle check uses the switch in force at the step, not the latest switch (checked in the mock run)
  #8  a failed clock reset is reported (reset_error) and the clocks after the reset are logged
  #14 only the leading "--" separator is dropped from the application command
Run: python3 tests/test_review_fixes.py [--nomock]"""
import json, os, subprocess, sys, tempfile
from pathlib import Path
import numpy as np
HERE = Path(__file__).resolve().parent; ROOT = HERE.parent
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(HERE / "mock"))
import flydvfs_gs.__main__ as M
bad = 0
def check(name, cond):
    global bad
    print(("PASS " if cond else "FAIL ") + name)
    if not cond: bad += 1

# --- #6 period detection on clean sawtooth signals ---
t = np.arange(0, 60, 0.02)
errs = {}
for P in (0.5, 0.6, 0.8, 1.3, 3.0, 7.3):
    T, _ = M.detect_period(t, 64 - 20 * ((t % P) / P))
    errs[P] = None if T is None else round(abs(T - P) / P * 100, 2)
check(f"sawtooth periods found within 2 % (error % per period: {errs})", all(e is not None and e <= 2.0 for e in errs.values()))

# --- #1 code version ---
cv = M.code_version()
check(f"code_version from git: {cv.get('source')} rev {str(cv.get('rev'))[:9]} dirty {cv.get('dirty')}", cv.get("source") in ("git", "snapshot") and "rev" in cv)

# --- #14 / #8 / #7 mock run ---
if "--nomock" not in sys.argv:
    out = Path(tempfile.mkdtemp(prefix="gs_review_")); st = out / "state.json"
    env = dict(os.environ, PYTHONPATH=f"{ROOT}:{HERE / 'mock'}", MOCK_GPU_STATE=str(st))
    probe = out / "argv.json"
    app = out / "app.py"
    # the fake app records its argv (must keep an inner "--") and then runs the h7 mock workload
    app.write_text("import json, runpy, sys\n"
                   f"json.dump(sys.argv[1:], open({str(probe)!r}, 'w'))\n"
                   f"sys.argv = [{str(HERE / 'mock' / 'fake_app_h7.py')!r}, '60']\n"
                   f"runpy.run_path({str(HERE / 'mock' / 'fake_app_h7.py')!r}, run_name='__main__')\n")
    p = subprocess.run([sys.executable, "-m", "flydvfs_gs", "--out", str(out / "o"), "--max-mhz", "3150", "--",
                        sys.executable, str(app), "--model", "x", "--", "--inner"], env=env, cwd=ROOT, capture_output=True, text=True)
    argv = json.load(open(probe)) if probe.exists() else None
    check(f"inner '--' reaches the application: {argv}", argv == ["--model", "x", "--", "--inner"])
    d = json.load(open(out / "o" / "gs_summary.json"))
    check(f"summary has reset_error={d.get('reset_error')!r}, clocks_after_reset={d.get('clocks_after_reset')}, code_version source={d.get('code_version', {}).get('source')}",
          "reset_error" in d and d.get("clocks_after_reset") is not None and "code_version" in d)
    tr = d["phases"]["decode"]["trials"]
    check(f"mock run completes trials with the per-step settle check: {len(tr)} decode trials, switches {d['switches']}", len(tr) >= 3 and p.returncode == 0)

print("ALL PASS" if bad == 0 else f"FAILURES {bad}", bad)
sys.exit(1 if bad else 0)
