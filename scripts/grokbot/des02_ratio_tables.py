"""grokbot des02 2B: baseline vs sustrel_95/90/85/80 vs h3, GENERATION WINDOW ONLY.
Window = tokenpowerbench batch_*_result.json energy.start_time..end_time (CLOCK_MONOTONIC, same base as nvml.csv t).
Energy = trapezoid integral of NVML instant power (nvml.csv, 100 ms) over that window (GeForce energy counter not used).
Duration = end - start; tokens = total_output_tokens; avg power = E/dur. Ratio stats from baseline steps.csv in the window.
usage: python des02_ratio_tables.py [ROOT=~/fly-dvfs-grokbot]  -> prints markdown, writes ratio_logs_des02/compare.md/.csv"""
import csv, glob, json, os, sys
R = sys.argv[1] if len(sys.argv) > 1 else os.path.expanduser("~/fly-dvfs-grokbot")
SHAPES = [f"alpaca_b{b}" for b in (8, 16, 32, 64, 128, 256)] + [f"longbench_b{b}" for b in (8, 16, 32, 64, 128, 256)] + ["alpaca_b256_o2000", "longbench_b256_o2000"]
ARMS = [("baseline", "ratio_logs_des02/2B")] + [(f"sustrel_{p}", f"static_des02/sustrel_{p}/2B") for p in (95, 90, 85, 80)] + [("h3", "h3_logs_des02/2B")]

def load(d):
    js = glob.glob(f"{d}/bench/**/batch_*_result.json", recursive=True)
    nv = f"{d}/nvml.csv" if os.path.exists(f"{d}/nvml.csv") else f"{d}/sampler/nvml.csv"
    if not js or not os.path.exists(nv): return None
    j = json.load(open(js[0])); e = j["energy"]; t0, t1 = e["start_time"], e["end_time"]
    rows = [(float(r["t"]), float(r["power_w"])) for r in csv.DictReader(open(nv))]
    w = [(t, p) for t, p in rows if t0 <= t <= t1]
    if len(w) < 2: return None
    E = sum((b[0] - a[0]) * (a[1] + b[1]) / 2 for a, b in zip(w, w[1:]))
    dur = t1 - t0; tok = j["total_output_tokens"]
    return dict(E=E, dur=dur, P=E / dur, jpt=E / tok, tok=tok, t0=t0, t1=t1, d=d)

def ratio(d, t0, t1):
    f = f"{d}/steps.csv"
    if not os.path.exists(f): return None
    st = [r for r in csv.DictReader(open(f)) if t0 <= float(r["t"]) <= t1]
    if len(st) < 2: return None
    n = len(st); dec = pre = mix = 0; tpre = ttot = 0.0; pt = tt = 0
    for a, b in zip(st, st[1:]):
        dt = float(b["t"]) - float(a["t"]); ttot += dt
        p = int(a["prefill_tokens"]); dd = int(a["decode_tokens"])
        if p > 0: tpre += dt
    for a in st:
        p = int(a["prefill_tokens"]); dd = int(a["decode_tokens"]); pt += p; tt += p + dd
        if p == 0: dec += 1
        elif dd == 0: pre += 1
        else: mix += 1
    return dict(dec=100 * dec / n, pre=100 * pre / n, mix=100 * mix / n, tshare=100 * tpre / ttot, tokratio=pt / tt)

res = {a: {s: load(f"{R}/{p}/{s}") for s in SHAPES} for a, p in ARMS}
out = ["Generation window only (benchmark energy.start_time..end_time; NVML instant power integrated, 100 ms; load/idle excluded). 1 rep, Qwen3.5-2B, RTX 4070 Ti (des02).", ""]
out.append("| shape | arm | E (J) | dur (s) | avg P (W) | J/token | dE % | dDur % | cap MHz |"); out.append("|---|---|---|---|---|---|---|---|---|")
csvrows = []; agg = {a: [] for a, _ in ARMS}
for s in SHAPES:
    b = res["baseline"][s]
    for a, p in ARMS:
        r = res[a][s]
        if r is None: out.append(f"| {s} | {a} | n/a | | | | | | |"); continue
        cap = ""
        cf = f"{R}/{p}/{s}/cap.txt"
        if os.path.exists(cf):
            for l in open(cf):
                if "applied" in l: cap = l.split("target=")[1].split()[0]
        dE = 100 * (r["E"] / b["E"] - 1) if b else float("nan"); dD = 100 * (r["dur"] / b["dur"] - 1) if b else float("nan")
        if b and a != "baseline": agg[a].append((dE, dD, 100 * (r["jpt"] / b["jpt"] - 1)))
        out.append(f"| {s} | {a} | {r['E']:.0f} | {r['dur']:.1f} | {r['P']:.1f} | {r['jpt']:.4f} | {dE:+.1f} | {dD:+.1f} | {cap} |")
        csvrows.append([s, a, r["E"], r["dur"], r["P"], r["jpt"], r["tok"], dE, dD, cap])
out += ["", "Mean over shapes vs baseline (generation window): ", "", "| arm | n | mean dE % | mean dDur % | mean dJ/token % |", "|---|---|---|---|---|"]
for a, _ in ARMS[1:]:
    v = agg[a]
    if v: out.append(f"| {a} | {len(v)} | {sum(x[0] for x in v)/len(v):+.1f} | {sum(x[1] for x in v)/len(v):+.1f} | {sum(x[2] for x in v)/len(v):+.1f} |")
out += ["", "Ratio stats (baseline steps.csv, generation window): step % pure decode / pure prefill / mixed, prefill time share %, token prefill ratio", "",
        "| shape | decode % | prefill % | mixed % | prefill time % | token ratio |", "|---|---|---|---|---|---|"]
for s in SHAPES:
    b = res["baseline"][s]; q = ratio(f"{R}/ratio_logs_des02/2B/{s}", b["t0"], b["t1"]) if b else None
    out.append(f"| {s} | " + (f"{q['dec']:.1f} | {q['pre']:.1f} | {q['mix']:.1f} | {q['tshare']:.1f} | {q['tokratio']:.3f} |" if q else "n/a | | | | |"))
md = "\n".join(out); print(md)
open(f"{R}/ratio_logs_des02/compare.md", "w").write(md + "\n")
with open(f"{R}/ratio_logs_des02/compare.csv", "w", newline="") as f:
    w = csv.writer(f); w.writerow(["shape", "arm", "energy_j", "duration_s", "avg_power_w", "j_per_token", "tokens", "dE_pct", "dDur_pct", "cap_mhz"]); w.writerows(csvrows)
