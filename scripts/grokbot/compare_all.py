"""grokbot: compare every arm ever run on this server against its own baseline (read-only).
usage: compare_all.py [--csv out.csv] [filter-substring ...]
Trees: /data/fly-dvfs/trial_results (original fly-dvfs runs) and /data/fly-dvfs-grokbot/trial_results.
Baseline: arm 'baseline' of the same tree if it has the case, else the server's original baseline
(apl18 compare_20261111 / compare_9b_20261111, des02 trial_results/baseline, apl11 qwen35_2b_rN baseline)."""
import csv, glob, json, re, statistics as st, sys
CORE = ["alpaca_b8_o500", "alpaca_b64_o500", "alpaca_b256_o500", "longbench_b64_o500", "longbench_b256_o500"]
CASE_RE = re.compile(r"(alpaca|longbench)_b(\d+)_o(\d+)")
SKIP = ("dummy", "smoke", "warmup", "duration", "h1sanity")


def load(f):
    d = json.load(open(f)); e = d["energy"]
    return dict(E=e["gpu_energy_j"], dur=e["duration"], tok=d["total_output_tokens"], P=e["gpu_avg_power_w"])


def classify(p):
    rel = p.split("trial_results/", 1)[1]
    parts = rel.split("/")
    if any(s in rel for s in SKIP):
        return None
    if "fly-dvfs-grokbot" not in p:
        mm = re.match(r"(?:(qwen35_2b|qwen35_9b|qwen3_14b)_)?r\d+_(alpaca|longbench)_(.+)_b(\d+)_o(\d+)$", parts[0])
        if mm:  # apl11 original runs: <model>_rN_<ds>_<arm>_bB_oO
            model = {"qwen35_2b": "2B", "qwen35_9b": "9B", "qwen3_14b": "14B"}.get(mm.group(1), "unk")
            return "orig_apl11", mm.group(3), model, f"{mm.group(2)}_b{mm.group(4)}_o{mm.group(5)}"
    m = CASE_RE.search(rel)
    if not m:
        return None
    case = m.group(0)
    model = "9B" if ("9b" in parts[0].lower() or "/9B_" in p) else "2B"
    if "fly-dvfs-grokbot" in p:
        tree, arm = parts[0], parts[1]
    elif parts[0].startswith("compare"):
        tree, arm = "orig_" + parts[0], parts[2]
    elif len(parts) > 2 and parts[1].startswith("run"):
        tree, arm = "orig", parts[0]
    else:
        return None
    return tree, arm, model, case


runs = {}
for root in ("/data/fly-dvfs/trial_results", "/data/fly-dvfs-grokbot/trial_results"):
    for f in glob.glob(f"{root}/**/batch_*_result.json", recursive=True):
        c = classify(f)
        if c is None:
            continue
        try:
            runs.setdefault(c, []).append(load(f))
        except Exception:
            pass

# server fallback baseline: the original trees' baseline arm
fallback = {}
for (tree, arm, model, case), rs in runs.items():
    if tree.startswith("orig") and arm == "baseline":
        fallback.setdefault((model, case), []).extend(rs)


def mean(rs):
    return {k: st.mean(r[k] for r in rs) for k in rs[0]}


filt = [a for a in sys.argv[1:] if not a.startswith("--")]
out_csv = sys.argv[sys.argv.index("--csv") + 1] if "--csv" in sys.argv else None
if out_csv in filt:
    filt.remove(out_csv)
rows = []
for (tree, arm, model, case), rs in sorted(runs.items()):
    if arm == "baseline":
        continue
    if filt and not any(x in f"{tree}/{arm}" for x in filt):
        continue
    b = runs.get((tree, "baseline", model, case))
    btag = "own"
    if not b:
        b = fallback.get((model, case)); btag = "server-orig"
    if not b:
        continue
    m, bm = mean(rs), mean(b)
    jt, bjt = m["E"] / m["tok"], bm["E"] / bm["tok"]
    rows.append(dict(tree=tree, arm=arm, model=model, case=case, n=len(rs), nb=len(b), base=btag,
                     E=m["E"], dur=m["dur"], jt=jt, P=m["P"], bE=bm["E"], bdur=bm["dur"], bjt=bjt, bP=bm["P"],
                     dE=100 * (m["E"] / bm["E"] - 1), dDur=100 * (m["dur"] / bm["dur"] - 1),
                     dJt=100 * (jt / bjt - 1), dP=100 * (m["P"] / bm["P"] - 1)))
if out_csv:
    with open(out_csv, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0].keys())); w.writeheader(); w.writerows(rows)
print(f"{'tree/arm':40s} {'mdl':3s} {'base':11s} {'nC':>3s} | core5: {'dE%':>6s} {'dJt%':>6s} {'dDur%':>6s} {'dP%':>6s} | all: {'nC':>3s} {'dE%':>6s} {'dJt%':>6s} {'dDur%':>6s} {'dP%':>6s}")
groups = {}
for r in rows:
    groups.setdefault((r["tree"], r["arm"], r["model"]), []).append(r)
for (tree, arm, model), rs in sorted(groups.items()):
    core = [r for r in rs if r["case"] in CORE]
    def agg(xs):
        if not xs:
            return "   -      -      -      -  "
        return " ".join(f"{st.mean(x[k] for x in xs):+6.1f}" for k in ("dE", "dJt", "dDur", "dP"))
    bases = "/".join(sorted({r["base"] for r in rs}))
    print(f"{tree + '/' + arm:40s} {model:3s} {bases:11s} {len(core):3d} | core5: {agg(core) if len(core) == 5 else agg(core) + '*'} | all: {len(rs):3d} {agg(rs)}")
print("(* = core5 mean over fewer than 5 shapes)")
