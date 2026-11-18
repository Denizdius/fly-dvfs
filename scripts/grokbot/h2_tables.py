"""grokbot h2: markdown table of h2 arms vs h1_fb10 and static sustrel_90 (all vs their own/stored baseline).
usage: h2_tables.py CSV SERVER TREE [arm ...]"""
import csv, statistics as st, sys
path, server, tree = sys.argv[1:4]
arms = sys.argv[4:] or ["h2_5", "h2_3"]
rows = list(csv.DictReader(open(path)))
R = {}
for r in rows:
    if r["model"] != "2B":
        continue
    for k in ("E", "dur", "jt", "P", "dE", "dDur", "dJt", "dP"):
        r[k] = float(r[k])
    R[(r["tree"], r["arm"], r["case"])] = r
REF = [("h1_fb10", [(f"grokbot_h1f_{server}", "h1_fb10"), (f"grokbot_h1lb_{server}", "h1_fb10")])] + {
    "apl18": [("sustrel_90", [("grokbot_c4", "sustrel_90"), ("grokbot_c5", "sustrel_90")])],
    "des02": [("sustrel_90", [("grokbot_d3", "sustrel_90"), ("grokbot_d4", "sustrel_90")])],
    "apl11": [],
}[server]
cols = [(a, [(tree, a)]) for a in arms] + REF
cases = sorted({c for (t, a, c) in R if t == tree}, key=lambda c: (c.split("_")[0], int(c.split("_b")[1].split("_")[0]), c))
def pick(c, srcs):
    xs = [R[k] for t, a in srcs if (k := (t, a, c)) in R]
    return xs[0] if xs else None
print(f"\n### {server}: {tree} — dE % / dDur % / dJ/tok % vs baseline\n")
print("| shape | " + " | ".join(l for l, _ in cols) + " |")
print("|---|" + "---|" * len(cols))
acc = {l: [] for l, _ in cols}
for c in cases:
    cells = []
    for l, s in cols:
        x = pick(c, s)
        if x:
            acc[l].append((c, x)); cells.append(f"{x['dE']:+.1f} / {x['dDur']:+.1f} / {x['dJt']:+.1f}")
        else:
            cells.append("–")
    print(f"| {c} | " + " | ".join(cells) + " |")
common = [c for c in cases if all(pick(c, s) for _, s in cols)]
for label, cs in (("mean (all shapes each arm has)", None), (f"mean common shapes (n={len(common)})", common)):
    cells = []
    for l, s in cols:
        xs = [x for c, x in acc[l] if cs is None or c in cs]
        cells.append(f"{st.mean(x['dE'] for x in xs):+.1f} / {st.mean(x['dDur'] for x in xs):+.1f} / {st.mean(x['dJt'] for x in xs):+.1f} (n={len(xs)})" if xs else "–")
    print(f"| **{label}** | " + " | ".join(cells) + " |")
