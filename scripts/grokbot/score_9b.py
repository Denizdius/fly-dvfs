"""grokbot GB-7: score Qwen3.5-9B dynamic run vs uncapped 9B baseline, generation window only.
usage: score_9b.py SERVER [ARM_DIR] [BASE_DIR]
 apl11 defaults: h5_logs_apl11/9B vs base_logs_apl11/9B (new uncapped baseline, 2026-11-25)
 apl18 defaults: h5_logs/9B vs ratio_logs/9B (stored observe-only baseline)
Energy = trapezoid of nvml.csv power over bench energy.start_time..end_time (json gpu_energy_j fallback)."""
import csv, glob, json, os, sys
ROOT = os.path.expanduser("~/fly-dvfs-grokbot")
SHAPES = [f"alpaca_b{b}" for b in (8,16,32,64,128,256)] + ["alpaca_b256_o2000"] + \
         [f"longbench_b{b}" for b in (8,16,32,64,128,256)] + ["longbench_b256_o2000"]
srv = sys.argv[1]
MAXC = {"apl11": 1410, "apl18": 3105}[srv]
arm = sys.argv[2] if len(sys.argv) > 2 else {"apl11": "h5_logs_apl11/9B", "apl18": "h5_logs/9B"}[srv]
bas = sys.argv[3] if len(sys.argv) > 3 else {"apl11": "base_logs_apl11/9B", "apl18": "ratio_logs/9B"}[srv]
def trap(p): return sum((b[0]-a[0])*(a[1]+b[1])/2 for a, b in zip(p, p[1:])) if len(p) > 1 else None
def load(d):
    js = sorted(glob.glob(f"{d}/bench/**/batch_*_result.json", recursive=True))
    if not js: return None
    e = json.load(open(js[-1]))["energy"]; t0, t1 = e["start_time"], e["end_time"]; E = None; how = "json"
    for nv in (d + "/nvml.csv", d + "/sampler/nvml.csv"):
        if os.path.exists(nv):
            E = trap([(float(r["t"]), float(r["power_w"])) for r in csv.DictReader(open(nv)) if t0 <= float(r["t"]) <= t1]); how = "nvml"; break
    if E is None: E = e["gpu_energy_j"]
    s = None
    for n in ("h6_summary.json", "h5_summary.json"):
        if os.path.exists(f"{d}/{n}"): s = json.load(open(f"{d}/{n}")); break
    return dict(E=E, dur=t1 - t0, s=s, how=how)
def capstr(s):
    if not s or s.get("decode_level") is None: return ""
    ref = s.get("sustained_mhz") or MAXC; f = lambda x: f"{100*x*ref/MAXC:.1f}"
    d, p = s["decode_level"], s.get("prefill_level")
    return f(d) + (f"/p{f(p)}" if p is not None and s.get("prefill_mode") != "shared" else "")
print(f"## {srv} Qwen3.5-9B: {arm} vs {bas}; dE/dDur/dEDP %; cap % of max {MAXC} MHz (d/p)")
print("| shape | dE / dDur / dEDP | cap | base E (J) / dur (s) | method |"); print("|---|---|---|---|---|")
rows = []
for sh in SHAPES:
    a, b = load(f"{ROOT}/{arm}/{sh}"), load(f"{ROOT}/{bas}/{sh}")
    if not a or not b: print(f"| {sh} | missing ({'arm' if not a else 'base'}) | | | |"); continue
    r = (100*(a["E"]/b["E"]-1), 100*(a["dur"]/b["dur"]-1), 100*(a["E"]*a["dur"]/(b["E"]*b["dur"])-1)); rows.append(r)
    print(f"| {sh} | {'/'.join(f'{x:+.1f}' for x in r)} | {capstr(a['s'])} | {b['E']:.0f} / {b['dur']:.1f} | {a['how']}/{b['how']} |")
if rows: print(f"mean (n={len(rows)}): " + "/".join(f"{sum(r[i] for r in rows)/len(rows):+.2f}" for i in range(3)))
