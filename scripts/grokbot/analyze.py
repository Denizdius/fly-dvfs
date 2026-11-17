"""Compare grokbot runs against the existing 5090 baselines (read-only).
usage: analyze.py [exp ...]   (default: all grokbot_* experiments)"""
import glob, json, os, re, statistics as st, sys
T = "/data/fly-dvfs/trial_results"
G = "/data/fly-dvfs-grokbot/trial_results"
BASE = {"2B": "compare_20261111", "9B": "compare_9b_20261111"}
# des02 (RTX 4070 Ti): baselines live in trial_results/baseline/runN/<case>
DES02 = os.path.exists(f"{T}/baseline/run1")

def load(f):
    d = json.load(open(f)); e = d["energy"]
    return dict(E=e["gpu_energy_j"], dur=e["duration"], tok=d["total_output_tokens"], P=e["gpu_avg_power_w"])

def mean(rs):
    return {k: st.mean(r[k] for r in rs) for k in rs[0]}

base = {}
if DES02:
    BASE = {}
    for f in glob.glob(f"{T}/baseline/run*/*/local_*/batch_*_result.json"):
        base.setdefault(("2B", f.split("/")[-3]), []).append(load(f))
for m, tag in BASE.items():
    for f in glob.glob(f"{T}/{tag}/run*/baseline/*/local_*/batch_*_result.json"):
        case = f.split("/")[-3]
        base.setdefault((m, case), []).append(load(f))
rows = {}
extra = [a for a in sys.argv[1:] if a.startswith("/")]
for d in extra:  # existing des02 phase dirs, e.g. /data/fly-dvfs/trial_results/dvfs_agree2/run1
    for f in sorted(glob.glob(f"{d}/*/local_*/batch_*_result.json")):
        rows.setdefault(("old", d.split("trial_results/")[-1]), {}).setdefault(("2B", f.split("/")[-3]), []).append(load(f))
sys.argv = [sys.argv[0]] + [a for a in sys.argv[1:] if not a.startswith("/")]
exps = sys.argv[1:] or sorted(os.path.basename(p)[8:] for p in glob.glob(f"{G}/grokbot_*"))
for exp in exps:
    for f in sorted(glob.glob(f"{G}/grokbot_{exp}/*/*/local_*/batch_*_result.json")):
        p = f.split("/"); label, name = p[-4], p[-3]
        if label == "dummy": continue
        m, case = name.split("_", 1)
        rows.setdefault((exp, label), {}).setdefault((m, case), []).append(load(f))
print("baseline noise (2 runs): case  E_cv%  dur_cv%")
for k, v in sorted(base.items()):
    if len(v) > 1 and any(k in r for r in rows.values()):
        print(f"  {k[0]} {k[1]:22s} {100*st.pstdev([x['E'] for x in v])/st.mean([x['E'] for x in v]):5.2f} {100*st.pstdev([x['dur'] for x in v])/st.mean([x['dur'] for x in v]):5.2f}")
hdr = f"{'exp/label':26s} {'case':25s} {'n':>2s} {'E_base':>8s} {'E':>8s} {'Jtok_b':>7s} {'Jtok':>7s} {'dur_b':>7s} {'dur':>7s} {'P':>5s} {'dE%':>6s} {'dJpt%':>6s} {'dDur%':>6s} {'eff':>6s}"
summ = []
for (exp, label), cases in rows.items():
    print(hdr)
    dEs, dJs, dDs, Eb, Ec, Db, Dc = [], [], [], 0, 0, 0, 0
    for k in sorted(cases):
        if k not in base: print("  no baseline for", k); continue
        b, c = mean(base[k]), mean(cases[k])
        jb, jc = b["E"] / b["tok"], c["E"] / c["tok"]
        dE, dJ, dD = 100*(c["E"]/b["E"]-1), 100*(jc/jb-1), 100*(c["dur"]/b["dur"]-1)
        eff = (-dE/dD) if dD > 0.05 else float("inf")
        print(f"{exp+'/'+label:26s} {k[0]+'_'+k[1]:25s} {len(cases[k]):2d} {b['E']:8.0f} {c['E']:8.0f} {jb:7.4f} {jc:7.4f} {b['dur']:7.1f} {c['dur']:7.1f} {c['P']:5.0f} {dE:+6.1f} {dJ:+6.1f} {dD:+6.1f} {eff:6.2f}")
        dEs.append(dE); dJs.append(dJ); dDs.append(dD); Eb += b["E"]; Ec += c["E"]; Db += b["dur"]; Dc += c["dur"]
    if dEs:
        mE, mJ, mD = st.mean(dEs), st.mean(dJs), st.mean(dDs)
        summ.append((exp, label, len(dEs), mE, mJ, mD, 100*(Ec/Eb-1), 100*(Dc/Db-1)))
print("\nSUMMARY (mean of per-case %; 'tot' = summed energy/duration over the cases)")
print(f"{'exp':10s} {'label':28s} {'n':>2s} {'dE%':>6s} {'dJpt%':>6s} {'dDur%':>6s} {'eff':>6s} {'totE%':>6s} {'totD%':>6s}")
for exp, label, n, mE, mJ, mD, tE, tD in summ:
    eff = (-mE/mD) if mD > 0.05 else float("inf")
    print(f"{exp:10s} {label:28s} {n:2d} {mE:+6.1f} {mJ:+6.1f} {mD:+6.1f} {eff:6.2f} {tE:+6.1f} {tD:+6.1f}")
