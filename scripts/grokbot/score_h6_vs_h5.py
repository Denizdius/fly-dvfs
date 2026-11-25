"""grokbot GB-7: score h6 vs old h5 vs static v2 75/80 (Qwen3.5-2B), generation window only.
usage: score_h6_vs_h5.py SERVER [--pick]   SERVER = apl11 | apl18
Baselines: h5_replay/results_table_h5.csv (A100 qwen35_2b r1/r2 mean; 5090 compare_20261111 mean).
Energy = trapezoid of nvml.csv power over bench energy.start_time..end_time (same as earlier tables).
--pick prints only 'h5' or 'h6' (lower mean dEDP over shapes both completed; tie/none -> h5)."""
import csv, glob, json, os, sys
ROOT = os.path.expanduser("~/fly-dvfs-grokbot")
SHAPES = [f"alpaca_b{b}" for b in (8,16,32,64,128,256)] + ["alpaca_b256_o2000"] + \
         [f"longbench_b{b}" for b in (8,16,32,64,128,256)] + ["longbench_b256_o2000"]
srv = sys.argv[1]; pick = "--pick" in sys.argv
GPU, MAXC, BASEARM = {"apl11": ("A100", 1410, "baseline"), "apl18": ("5090", 3105, "baseline_compare_20261111")}[srv]
sfx = "_apl11" if srv == "apl11" else ""
def trap(p): return sum((b[0]-a[0])*(a[1]+b[1])/2 for a, b in zip(p, p[1:])) if len(p) > 1 else None
def load(d):
    js = sorted(glob.glob(f"{d}/bench/**/batch_*_result.json", recursive=True))
    if not js: return None
    e = json.load(open(js[-1]))["energy"]; t0, t1 = e["start_time"], e["end_time"]
    E = None
    if os.path.exists(d + "/nvml.csv"):
        E = trap([(float(r["t"]), float(r["power_w"])) for r in csv.DictReader(open(d + "/nvml.csv")) if t0 <= float(r["t"]) <= t1])
    if E is None: E = e["gpu_energy_j"]
    s = None
    for n in ("h6_summary.json", "h5_summary.json"):
        if os.path.exists(f"{d}/{n}"): s = json.load(open(f"{d}/{n}")); break
    return dict(E=E, dur=t1 - t0, s=s)
base = {r["shape"]: (float(r["baseline_E"]), float(r["baseline_dur"])) for r in csv.DictReader(open(f"{ROOT}/h5_replay/results_table_h5.csv"))
        if r["gpu"] == GPU and r["arm"] == BASEARM}
ARMS = {"s80": f"static_{srv}_v2/sustrel_80/2B", "s75": f"static_{srv}_v2/sustrel_75/2B",
        "h5": f"h5_logs{sfx}/2B", "h6": f"h6_logs{sfx}/2B"}
def capstr(s):
    if not s: return ""
    ref = s.get("sustained_mhz") or MAXC
    d = s.get("decode_level"); p = s.get("prefill_level")
    f = lambda x: f"{100*x*ref/MAXC:.1f}"
    if d is None: return ""
    return f"{f(d)}" + (f"/p{f(p)}" if p is not None and s.get("prefill_mode") != "shared" else "")
res = {}
for a, rel in ARMS.items():
    for sh in SHAPES:
        m = load(f"{ROOT}/{rel}/{sh}")
        if m and sh in base:
            bE, bD = base[sh]; dE = 100*(m["E"]/bE-1); dD = 100*(m["dur"]/bD-1); dP = 100*(m["E"]*m["dur"]/(bE*bD)-1)
            res[(a, sh)] = (dE, dD, dP, capstr(m["s"]) if a in ("h5", "h6") else "")
common = [sh for sh in SHAPES if ("h5", sh) in res and ("h6", sh) in res]
mean = lambda a, sh_list, i: sum(res[(a, s)][i] for s in sh_list)/len(sh_list) if sh_list else float("nan")
if pick:
    print("h6" if len(common) == 14 and mean("h6", common, 2) < mean("h5", common, 2) else "h5"); sys.exit(0)
print(f"## {GPU} ({srv}) Qwen3.5-2B: dE/dDur/dEDP %, caps % of max {MAXC} MHz (d=decode, p=prefill)")
print("| shape | static 80 | static 75 | old h5 | h5 cap | h6 | h6 cap |"); print("|---|---|---|---|---|---|---|")
c = lambda a, sh: "/".join(f"{x:+.1f}" for x in res[(a, sh)][:3]) if (a, sh) in res else "-"
for sh in SHAPES:
    print(f"| {sh} | {c('s80',sh)} | {c('s75',sh)} | {c('h5',sh)} | {res.get(('h5',sh),('','','',''))[3]} | {c('h6',sh)} | {res.get(('h6',sh),('','','',''))[3]} |")
for a in ARMS:
    sl = [s for s in SHAPES if (a, s) in res]
    print(f"mean {a} (n={len(sl)}): " + "/".join(f"{mean(a, sl, i):+.2f}" for i in range(3)))
w6 = sum(res[("h6", s)][2] < res[("h5", s)][2] for s in common)
print(f"common n={len(common)}: h5 mean dEDP {mean('h5', common, 2):+.2f}, h6 {mean('h6', common, 2):+.2f}; h6 wins {w6}/{len(common)}")
