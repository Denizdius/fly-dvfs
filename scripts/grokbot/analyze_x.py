"""Overhead experiments: compare every arm with the fresh 'baseline' arm of the same experiment.
usage: analyze_x.py EXP   (reads /data/fly-dvfs-grokbot/trial_results/grokbot_EXP)"""
import csv, glob, json, statistics as st, sys
R = f"/data/fly-dvfs-grokbot/trial_results/grokbot_{sys.argv[1]}"
def load(f):
    d = json.load(open(f)); e = d["energy"]
    return dict(E=e["gpu_energy_j"], dur=e["duration"], tok=d["total_output_tokens"], P=e["gpu_avg_power_w"])
def smi(d):
    sm, pw = [], []
    for f in glob.glob(d + "/smi_r*.csv"):
        for row in csv.reader(open(f)):
            try:
                if float(row[4]) >= 50: sm.append(float(row[1])); pw.append(float(row[3]))
            except (ValueError, IndexError): pass
    return (st.mean(sm) if sm else float("nan"), st.mean(pw) if pw else float("nan"))
data = {}
for d in glob.glob(f"{R}/*/*"):
    arm, case = d.split("/")[-2:]
    if arm == "dummy": continue
    runs = [load(f) for f in sorted(glob.glob(d + "/local_*/batch_*_result.json"))]
    if runs: data.setdefault(case, {})[arm] = (runs, smi(d))
arms = sorted({a for c in data.values() for a in c}, key=lambda a: (a != "baseline", a))
print(f"{'case':24s} {'arm':12s} {'n':>2s} {'E_J':>8s} {'J/tok':>7s} {'dur_s':>7s} {'P_W':>5s} {'smiSM':>6s} {'smiP':>5s} {'dE%':>6s} {'dJt%':>6s} {'dDur%':>6s} {'dP%':>6s}  E_spread%")
agg = {a: [] for a in arms}
for case in sorted(data):
    b = data[case].get("baseline")
    for a in arms:
        if a not in data[case]: continue
        runs, (sm, sp) = data[case][a]
        m = {k: st.mean(r[k] for r in runs) for k in runs[0]}
        jt = m["E"] / m["tok"]
        spread = 100 * (max(r["E"] for r in runs) - min(r["E"] for r in runs)) / m["E"]
        if b:
            bm = {k: st.mean(r[k] for r in b[0]) for k in b[0][0]}
            dE, dJ, dD, dP = (100*(m["E"]/bm["E"]-1), 100*(jt/(bm["E"]/bm["tok"])-1), 100*(m["dur"]/bm["dur"]-1), 100*(m["P"]/bm["P"]-1))
            agg[a].append((dE, dJ, dD, dP))
        else:
            dE = dJ = dD = dP = float("nan")
        print(f"{case:24s} {a:12s} {len(runs):2d} {m['E']:8.0f} {jt:7.4f} {m['dur']:7.1f} {m['P']:5.0f} {sm:6.0f} {sp:5.0f} {dE:+6.1f} {dJ:+6.1f} {dD:+6.1f} {dP:+6.1f}  {spread:5.2f}")
print("\nMEAN over cases vs fresh baseline:")
for a in arms:
    if agg[a]:
        print(f"  {a:12s} n_cases={len(agg[a])} dE={st.mean(x[0] for x in agg[a]):+6.2f}% dJ/tok={st.mean(x[1] for x in agg[a]):+6.2f}% dDur={st.mean(x[2] for x in agg[a]):+6.2f}% dP={st.mean(x[3] for x in agg[a]):+6.2f}%")
