"""grokbot h1: markdown comparison tables from compare_all CSV. usage: h1_tables.py CSV SERVER EXP"""
import csv, json, glob, statistics as st, sys
from collections import defaultdict
path, server, exp = sys.argv[1:4]
rows = list(csv.DictReader(open(path)))
for r in rows:
    for k in ("E", "dur", "jt", "P", "bE", "bdur", "bjt", "bP", "dE", "dDur", "dJt", "dP"):
        r[k] = float(r[k])
R = {(r["tree"], r["arm"], r["case"]): r for r in rows if r["model"] == "2B"}
OLD = {
    "apl18": [("sustrel_90 (c4)", [("grokbot_c4", "sustrel_90"), ("grokbot_c5", "sustrel_90")]),
              ("sustrel_93 (c4)", [("grokbot_c4", "sustrel_93"), ("grokbot_c5", "sustrel_93")]),
              ("p3 dyn_90", [("grokbot_p3", "dyn_90")]), ("p3 dyn_85", [("grokbot_p3", "dyn_85")]),
              ("CUPTI orig current", [("orig_compare_20261111", "current")]),
              ("CUPTI orig twoway", [("orig_compare_20261111", "twoway")]),
              ("h1s h1_fb (smoke)", [("grokbot_h1s", "h1_fb")])],
    "des02": [("sustrel_90 (d3/d4)", [("grokbot_d3", "sustrel_90"), ("grokbot_d4", "sustrel_90")]),
              ("sustrel_85 (d3)", [("grokbot_d3", "sustrel_85")]),
              ("CUPTI orig dvfs", [("orig", "dvfs")]), ("CUPTI orig span_cuts", [("orig", "dvfs_span_cuts")]),
              ("CUPTI orig agree2", [("orig", "dvfs_agree2")])],
    "apl11": [("CUPTI orig newest", [("orig_apl11", "newest")]), ("CUPTI orig two_level", [("orig_apl11", "two_level")])],
}[server]
tree = f"grokbot_{exp}"
cases = sorted({c for (t, a, c) in R if t == tree}, key=lambda c: (c.split("_")[0], int(c.split("_b")[1].split("_")[0]), c))
arms = ["h1_obs", "h1_fb", "h1_fb10"]
def old(c, srcs):
    xs = [R[(t, a, c)] for t, a in srcs if (t, a, c) in R]
    return xs[0] if xs else None
print(f"\n### {server}: h1 arms, absolute (E J / J/tok / dur s / P W) and % vs stored baseline\n")
print("| shape | baseline E / J/tok / dur / P | " + " | ".join(f"{a} E / J/tok / dur / P" for a in arms) + " | " + " | ".join(f"{a} dE / dJt / dDur / dP" for a in arms) + " |")
print("|" + "---|" * (2 + 2 * len(arms)))
agg = defaultdict(list)
for c in cases:
    b = next((R[(tree, a, c)] for a in arms if (tree, a, c) in R), None)
    cells = [c, f"{b['bE']:.0f} / {b['bjt']:.4f} / {b['bdur']:.1f} / {b['bP']:.0f}" + ("" if b["base"] == "own" else "")]
    for a in arms:
        r = R.get((tree, a, c)); cells.append("-" if not r else f"{r['E']:.0f} / {r['jt']:.4f} / {r['dur']:.1f} / {r['P']:.0f}")
    for a in arms:
        r = R.get((tree, a, c))
        if r:
            agg[a].append(r); cells.append(f"{r['dE']:+.1f} / {r['dJt']:+.1f} / {r['dDur']:+.1f} / {r['dP']:+.1f}")
        else:
            cells.append("-")
    print("| " + " | ".join(cells) + " |")
m = ["**mean**", f"n={len(cases)}"] + [""] * len(arms)
for a in arms:
    xs = agg[a]
    m.append("-" if not xs else "**" + " / ".join(f"{st.mean(x[k] for x in xs):+.1f}" for k in ("dE", "dJt", "dDur", "dP")) + "**")
print("| " + " | ".join(m) + " |")
print(f"\nbaseline source: {sorted({R[(tree, a, c)]['base'] for a in arms for c in cases if (tree, a, c) in R})}")
print(f"\n### {server}: dE / dDur % per shape vs older results (each vs its own baseline)\n")
cols = [("h1_fb", [(tree, "h1_fb")]), ("h1_fb10", [(tree, "h1_fb10")])] + OLD
print("| shape | " + " | ".join(n for n, _ in cols) + " |")
print("|" + "---|" * (1 + len(cols)))
allc = sorted({c for n, s in cols for (t, a) in s for (tt, aa, c) in R if (tt, aa) == (t, a)}, key=lambda c: (c.split("_")[0], int(c.split("_b")[1].split("_")[0]), c))
core = ["alpaca_b8_o500", "alpaca_b64_o500", "alpaca_b256_o500", "longbench_b64_o500", "longbench_b256_o500"]
for c in allc:
    cells = [c]
    for n, s in cols:
        r = old(c, s); cells.append("-" if not r else f"{r['dE']:+.1f} / {r['dDur']:+.1f}")
    print("| " + " | ".join(cells) + " |")
for label, sel in (("mean over shapes h1_fb ran", set(c for (t, a, c) in R if (t, a) == (tree, "h1_fb"))), ("mean core-5", set(core))):
    cells = [f"**{label}**"]
    for n, s in cols:
        xs = [old(c, s) for c in sel if old(c, s)]
        cells.append("-" if not xs else f"{st.mean(x['dE'] for x in xs):+.1f} / {st.mean(x['dDur'] for x in xs):+.1f} (n={len(xs)})")
    print("| " + " | ".join(cells) + " |")
# switch stats
print(f"\n### {server}: controller stats ({exp})\n")
S = defaultdict(list)
for f in glob.glob(f"/data/fly-dvfs-grokbot/flydvfs-results/grokbot_{exp}/*/*/r1/fb_summary.json"):
    d = json.load(open(f)); arm = f.split("/")[-4]
    if d["hook"]["received"] == 0:
        continue
    S[arm].append(d)
print("| arm | runs | switches mean (min-max) | switch latency down / up ms (median) | first step after launch s | hook msgs / gaps | time share at level 1.0/0.95/0.9/0.85/0.8/0.75/0.7 % |")
print("|---|---|---|---|---|---|---|")
for arm in arms:
    ds = S.get(arm, [])
    if not ds:
        continue
    sw = [d["switches"] for d in ds]
    lat = [d.get("switch_latency", {}) for d in ds]
    dn = [l["down_ms"] for l in lat if "down_ms" in l]; up = [l["up_ms"] for l in lat if "up_ms" in l]
    fs = [d["hook"]["first_step_after_launch_s"] for d in ds if d["hook"]["first_step_after_launch_s"]]
    lt = defaultdict(float)
    for d in ds:
        for k, v in d["level_time_s"].items():
            lt[k] += v
    tot = sum(lt.values()) or 1
    share = "/".join(f"{100 * lt[k] / tot:.0f}" for k in ("1.0", "0.95", "0.9", "0.85", "0.8", "0.75", "0.7"))
    note = " (logical, no clock change)" if arm == "h1_obs" else ""
    print(f"| {arm} | {len(ds)} | {st.mean(sw):.0f} ({min(sw)}-{max(sw)}){note} | "
          f"{(st.median(dn) if dn else float('nan')):.0f} / {(st.median(up) if up else float('nan')):.0f} | "
          f"{min(fs):.1f}-{max(fs):.1f} | {sum(d['hook']['received'] for d in ds)} / {sum(d['hook']['seq_gaps'] for d in ds)} | {share} |")
