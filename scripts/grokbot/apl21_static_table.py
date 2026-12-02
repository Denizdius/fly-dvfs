"""apl21 (RTX PRO 6000) Qwen3.5-2B static-cap table, generation window only.
Energy = trapezoid of logger nvml.csv power over bench energy.start_time..end_time (same as score_h6_vs_h5.py).
Per arm = sum over the 14 shapes (dummies excluded). Writes static_apl21_v2/{table_arms.md,per_shape.csv}."""
import csv, glob, json, os, statistics
ROOT = os.path.expanduser("~/fly-dvfs-grokbot/static_apl21_v2"); MAXC = 2430
SHAPES = [f"alpaca_b{b}" for b in (8,16,32,64,128,256)] + ["alpaca_b256_o2000"] + \
         [f"longbench_b{b}" for b in (8,16,32,64,128,256)] + ["longbench_b256_o2000"]
def trap(p): return sum((b[0]-a[0])*(a[1]+b[1])/2 for a, b in zip(p, p[1:])) if len(p) > 1 else None
def load(d):
    js = sorted(glob.glob(f"{d}/bench/**/batch_*_result.json", recursive=True))
    if not js: return None
    r = json.load(open(js[-1])); e = r["energy"]; t0, t1 = e["start_time"], e["end_time"]
    rows = [r2 for r2 in csv.DictReader(open(d + "/nvml.csv")) if t0 <= float(r2["t"]) <= t1] if os.path.exists(d + "/nvml.csv") else []
    E = trap([(float(x["t"]), float(x["power_w"])) for x in rows]) or e["gpu_energy_j"]
    sm = statistics.median(float(x["sm_mhz"]) for x in rows if float(x["util_gpu"]) >= 60) if any(float(x["util_gpu"]) >= 60 for x in rows) else None
    cap = None
    if os.path.exists(d + "/cap.txt"):
        for l in open(d + "/cap.txt"):
            if " applied " in l or " issued " in l: cap = l.split()
    return dict(E=E, dur=t1 - t0, tok=r["total_output_tokens"], sm=sm, benchE=e["gpu_energy_j"], cap=cap)
arms = sorted([int(p.split("_")[-1]) for p in glob.glob(f"{ROOT}/sustrel_*")], reverse=True)
per = {}; 
for a in arms:
    for sh in SHAPES:
        m = load(f"{ROOT}/sustrel_{a}/2B/{sh}")
        if m: per[(a, sh)] = m
with open(f"{ROOT}/per_shape.csv", "w", newline="") as f:
    w = csv.writer(f); w.writerow(["pct","shape","energy_j","bench_energy_j","duration_s","mean_power_w","tokens","j_per_token","median_busy_sm_mhz","dE_pct","dDur_pct"])
    for (a, sh), m in per.items():
        b = per.get((100, sh))
        w.writerow([a, sh, f"{m['E']:.1f}", f"{m['benchE']:.1f}", f"{m['dur']:.3f}", f"{m['E']/m['dur']:.2f}", m["tok"], f"{m['E']/m['tok']:.5f}",
                    m["sm"], f"{100*(m['E']/b['E']-1):+.2f}" if b else "", f"{100*(m['dur']/b['dur']-1):+.2f}" if b else ""])
out = ["| arm | cap MHz | % of max | median busy SM MHz | shapes | energy (J) | duration (s) | mean power (W) | J/token | tokens | dE vs base | dDur vs base | dPower vs base | dJ/tok vs base |",
       "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
base = None
for a in arms:
    sl = [sh for sh in SHAPES if (a, sh) in per]
    if not sl: continue
    # compare only on shapes the baseline also has
    E = sum(per[(a, s)]["E"] for s in sl); D = sum(per[(a, s)]["dur"] for s in sl); T = sum(per[(a, s)]["tok"] for s in sl)
    sms = [per[(a, s)]["sm"] for s in sl if per[(a, s)]["sm"]]
    capm = round(a/100*MAXC) if a < 100 else None
    row = dict(E=E, D=D, T=T, P=E/D, J=E/T)
    if a == 100: base = row; bsl = sl
    d = lambda k: f"{100*(row[k]/base[k]-1):+.1f}%" if base and a != 100 and sl == bsl else ("—" if a == 100 else "n/a")
    out.append(f"| {'baseline (uncapped)' if a==100 else f'static {a}%'} | {capm or '—'} | {a if a<100 else '—'} | {statistics.median(sms):.0f} | {len(sl)} | {E:.0f} | {D:.1f} | {E/D:.1f} | {E/T:.4f} | {T} | {d('E')} | {d('D')} | {d('P')} | {d("J")} |")
txt = "\n".join(out); open(f"{ROOT}/table_arms.md", "w").write(txt + "\n"); print(txt)
