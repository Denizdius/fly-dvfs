"""grokbot: summarize g1 (des02) / gpm (apl18) runs vs reused baselines.
usage: g_analyze.py EXP BASE_EXP   (dirs under /data/fly-dvfs-grokbot/trial_results/grokbot_*)"""
import csv, glob, json, os, statistics as st, sys, collections
R = "/data/fly-dvfs-grokbot/trial_results/grokbot_"
exp, base = sys.argv[1], sys.argv[2]
def res(d):
    fs = sorted(glob.glob(d + "/local_*/batch_*_result.json")) or sorted(glob.glob(d + "/**/batch_*_result.json", recursive=True))
    if not fs: return None
    j = json.load(open(fs[-1])); e = j["energy"]
    return dict(E=e["gpu_energy_j"], dur=e["duration"], tok=j["total_output_tokens"], P=e["gpu_avg_power_w"])
def smi(d, busy):
    rows = []
    for f in glob.glob(d + "/smi_r*.csv"):
        for r in csv.reader(open(f)):
            r = [x.strip() for x in r]
            try: rows.append(dict(sm=float(r[1]), mem=float(r[2]), p=float(r[3]), u=float(r[4]), ps=r[5] if len(r) > 5 else "?", er=r[8] if len(r) > 8 else "?"))
            except (ValueError, IndexError): pass
    if busy: rows = [x for x in rows if x["u"] >= 50]
    else: rows = rows[int(len(rows) * 0.25):-5]  # idle: skip startup quarter + tail
    if not rows: return None
    ps = collections.Counter(x["ps"] for x in rows).most_common(2)
    er = collections.Counter(x["er"] for x in rows).most_common(3)
    return dict(n=len(rows), P=st.mean(x["p"] for x in rows), sm=st.mean(x["sm"] for x in rows), smmed=st.median(x["sm"] for x in rows),
                mem=st.mean(x["mem"] for x in rows), ps=ps, er=er)
def show(tag, d, busy, b=None):
    r, s = res(d), smi(d, busy)
    line = f"{tag:34s}"
    if r and not busy: r = None
    if r:
        jt = r["E"] / r["tok"]; line += f" E={r['E']:8.0f}J dur={r['dur']:6.1f}s J/tok={jt:.4f} P={r['P']:5.1f}W"
        if b:
            line += f" | dE={100*(r['E']/b['E']-1):+5.1f}% dDur={100*(r['dur']/b['dur']-1):+5.1f}% dJt={100*(jt/(b['E']/b['tok'])-1):+5.1f}% dP={100*(r['P']/b['P']-1):+5.1f}%"
    if s: line += f"\n{'':34s} smi n={s['n']} P={s['P']:.1f}W SM={s['sm']:.0f}(med {s['smmed']:.0f})MHz MEM={s['mem']:.0f}MHz pstate={s['ps']} reasons={s['er']}"
    print(line); return r
for case_dir in sorted(glob.glob(R + exp + "/*/*")):
    arm, case = case_dir.split("/")[-2:]
    if arm == "dummy": continue
    busy = not case.startswith("idle")
    bdir = f"{R}{exp}/baseline/{case}" if os.path.isdir(f"{R}{exp}/baseline/{case}") else f"{R}{base}/baseline/{case}"
    b = res(bdir) if busy else None
    print(f"== {case} {arm}")
    show(f"  baseline ({bdir.split('grokbot_')[1].split('/')[0]})", bdir, busy) if arm != "baseline" else None
    show(f"  {arm}", case_dir, busy, b)
for g in glob.glob(R + exp + "/*/*/gpm_r*.csv"):
    rows = list(csv.DictReader(open(g)))
    def m(k, f=lambda x: True):
        v = [float(r[k]) for r in rows if r[k] != "nan" and f(r)]; return (st.mean(v) if v else float("nan"), len(v))
    busy = lambda r: r["gr_util"] != "nan" and float(r["gr_util"]) > 50
    print(f"GPM {g.split('grokbot_')[1]} samples={len(rows)} nan={sum(r['sm_util']=='nan' for r in rows)} "
          + " ".join(f"{k}={m(k, busy)[0]:.1f}" for k in ("sm_util", "sm_occ", "dram_bw_util", "gr_util", "any_tensor")) + " (busy samples)")
    dt = [float(rows[i+1]["t"]) - float(rows[i]["t"]) for i in range(len(rows) - 1)]
    if dt: print(f"    interval mean={1000*st.mean(dt):.1f} ms max={1000*max(dt):.1f} ms")
