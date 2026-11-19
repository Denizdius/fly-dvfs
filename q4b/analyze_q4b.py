"""q4b tables. usage: analyze_q4b.py overhead RUNDIR | campaign BASEDIR
overhead: RUNDIR/plain/<ds>_b<B>_<mode>/local_*/batch_*_result.json, mode baseline|rate-250
campaign: BASEDIR/run1/<arm>/<ds>_b<B>_o<O>/local_*/batch_*_result.json"""
import glob, json, os, statistics as st, sys
def load(d):
    fs = sorted(glob.glob(d + "/local_*/batch_*_result.json"))
    if not fs: return None
    x = json.load(open(fs[-1])); e = x["energy"]
    r = dict(E=e["gpu_energy_j"], dur=e["duration"], tok=x["total_output_tokens"], P=e["gpu_avg_power_w"], Ec=float("nan"))
    c = d + "/nvml_energy.csv"
    if os.path.exists(c):
        pts = []
        for line in open(c).read().splitlines()[1:]:
            v = line.split(",")
            try: pts.append((float(v[0]), float(v[1]) / 1000))
            except ValueError: pass
        def at(t):
            for (t0, e0), (t1, e1) in zip(pts, pts[1:]):
                if t0 <= t <= t1: return e0 + (e1 - e0) * (t - t0) / (t1 - t0)
            return None
        a, b = at(e["start_time"]), at(e["end_time"])
        if a is not None and b is not None: r["Ec"] = b - a
    return r
def row(case, a, b, extra=""):
    jt, bj = a["E"]/a["tok"], b["E"]/b["tok"]
    d = (100*(a["E"]/b["E"]-1), 100*(a["dur"]/b["dur"]-1), 100*(a["P"]/b["P"]-1), 100*(jt/bj-1))
    print(f"{case:26s} {b['E']:8.0f} {a['E']:8.0f} {b['dur']:7.1f} {a['dur']:7.1f} {b['P']:5.0f} {a['P']:5.0f} {bj:.4f} {jt:.4f} | dE {d[0]:+6.1f} dT {d[1]:+6.1f} dP {d[2]:+6.1f} dJt {d[3]:+6.1f} {extra}")
    if a["Ec"] == a["Ec"] and b["Ec"] == b["Ec"]:
        print(f"{'':26s} counter: E_base {b['Ec']:8.0f} ({100*(b['Ec']/b['E']-1):+.1f}% vs power-int) E_arm {a['Ec']:8.0f} ({100*(a['Ec']/a['E']-1):+.1f}%) dE_counter {100*(a['Ec']/b['Ec']-1):+6.1f}")
    return d
mode, root = sys.argv[1], sys.argv[2]
print(f"{'case':26s} {'E_base':>8s} {'E_arm':>8s} {'T_base':>7s} {'T_arm':>7s} {'P_b':>5s} {'P_a':>5s} J/tok_b J/tok_a")
agg = []
if mode == "overhead":
    for ds in ("alpaca", "longbench"):
        for B in (64, 128, 256):
            b = load(f"{root}/plain/{ds}_b{B}_baseline"); a = load(f"{root}/plain/{ds}_b{B}_rate-250")
            if b and a:
                n = sum(1 for _ in open(f"{root}/plain/{ds}_b{B}_rate-250/samples.jsonl")) if os.path.exists(f"{root}/plain/{ds}_b{B}_rate-250/samples.jsonl") else -1
                agg.append(row(f"{ds}_b{B}", a, b, f"samples={n}"))
else:
    for d in sorted(glob.glob(f"{root}/run1/baseline/*")):
        case = os.path.basename(d); b = load(d); a = load(f"{root}/run1/bece6f9/{case}")
        if b and a: agg.append(row(case, a, b))
if agg:
    m = [st.mean(x[i] for x in agg) for i in range(4)]
    print(f"MEAN n={len(agg)}: dE {m[0]:+.2f}% dT {m[1]:+.2f}% dP {m[2]:+.2f}% dJ/tok {m[3]:+.2f}%")
