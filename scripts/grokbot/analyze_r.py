"""Raw PM-sampling window readings for readings campaigns (r1...). usage: analyze_r.py EXP
Uses windows with t1>t0, not the first of a session, and keeps 'loaded' windows = middle 80% by time.
Reports per arm: n windows, median/p10/p90 of active/elapsed ratios, DRAM GB/s, GR ratio, GPC clock."""
import glob, json, statistics as st, sys
exp = sys.argv[1]
R = f"/data/fly-dvfs-grokbot/flydvfs-results/grokbot_{exp}"
def q(v, p):
    v = sorted(v); return v[min(len(v)-1, int(p*len(v)))] if v else float('nan')
for f in sorted(glob.glob(f"{R}/*/*/r*/raw.jsonl")):
    arm = f.split("/")[-4]
    rows = [json.loads(l) for l in open(f) if l.strip()]
    rows = [r for r in rows if not r.get("first") and r["t1"] > r["t0"]]
    if not rows: print(arm, "no windows"); continue
    a, b = int(0.1*len(rows)), int(0.9*len(rows)); mid = rows[a:b] or rows
    keys = [k for k in rows[0] if k not in ("t0", "t1", "first")]
    out = {}
    def add(name, vals):
        vals = [x for x in vals if x == x]
        if vals: out[name] = (q(vals, .1), st.median(vals), q(vals, .9))
    dt = lambda r: (r["t1"]-r["t0"])*1e-9
    add("win_ms", [dt(r)*1e3 for r in mid])
    for k in keys:
        if k.endswith(".sum") and "bytes" in k: add(k+" GB/s", [r[k]/dt(r)/1e9 for r in mid])
        elif "pct" in k or "per_second" in k or k.endswith(".avg") or k.endswith(".max"): add(k, [r[k] for r in mid])
        else: add(k, [r[k] for r in mid])
    if "sm__cycles_active.sum" in keys and "sm__cycles_elapsed.sum" in keys:
        add("RATIO sm_active.sum/sm_elapsed.sum", [r["sm__cycles_active.sum"]/r["sm__cycles_elapsed.sum"] for r in mid if r["sm__cycles_elapsed.sum"] > 0])
    if "sm__cycles_active.avg" in keys and "sm__cycles_elapsed.avg" in keys:
        add("RATIO sm_active.avg/sm_elapsed.avg", [r["sm__cycles_active.avg"]/r["sm__cycles_elapsed.avg"] for r in mid if r["sm__cycles_elapsed.avg"] > 0])
    if "gr__cycles_active.sum" in keys and "gr__cycles_elapsed.max" in keys:
        add("RATIO gr_active.sum/gr_elapsed.max", [r["gr__cycles_active.sum"]/r["gr__cycles_elapsed.max"] for r in mid if r["gr__cycles_elapsed.max"] > 0])
    if "sm__cycles_elapsed.sum" in keys:
        add("sm_elapsed.sum/win/1e9 (=SMs*GHz)", [r["sm__cycles_elapsed.sum"]/dt(r)/1e9 for r in mid])
    print(f"== {arm}  windows={len(rows)} (mid {len(mid)})")
    for k, (lo, md, hi) in out.items():
        print(f"   {k:55s} p10={lo:.4g}  med={md:.4g}  p90={hi:.4g}")
