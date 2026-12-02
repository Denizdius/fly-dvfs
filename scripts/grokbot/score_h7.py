#!/usr/bin/env python3
"""Score h7 runs vs the 100% baseline, every static cap, the best static cap per shape, h5 and the phase oracle (des02 + apl21).
Generation window only: energy = trapezoid of nvml.csv power over bench energy.start_time..end_time; EDP = energy x duration.
Caps in % of MAX clock and MHz. Read-only on the logs.
usage: score_h7.py SERVER [OUT_DIR]   SERVER = des02 | apl21   (default OUT_DIR /tmp/h7_score_<server>)"""
import csv, json, os, sys
from pathlib import Path
ROOT = Path(os.environ.get("FLYDVFS_ROOT", os.path.expanduser("~/fly-dvfs-grokbot")))
SRV = sys.argv[1] if len(sys.argv) > 1 else "des02"
OUT = Path(sys.argv[2] if len(sys.argv) > 2 else f"/tmp/h7_score_{SRV}"); OUT.mkdir(parents=True, exist_ok=True)
CFG = {"des02": dict(maxc=3150, base="ratio_logs_des02/2B", static="static_des02_v2", h5="h5_logs_des02/2B", po="po_logs_des02/2B", h7="h7_logs_des02/2B"),
       "apl21": dict(maxc=2430, base="static_apl21_v2/sustrel_100/2B", static="static_apl21_v2", h5="h5_logs_apl21/2B", po="po_logs_apl21/2B", h7="h7_logs_apl21/2B")}[SRV]

def load(d):
    d = Path(d)
    js = sorted(d.glob("bench/**/batch_*_result.json"))
    if not js or not (d / "nvml.csv").exists():
        return None
    r = json.load(open(js[-1])); e = r["energy"]; t0, t1 = float(e["start_time"]), float(e["end_time"])
    pts = [(float(x["t"]), float(x["power_w"])) for x in csv.DictReader(open(d / "nvml.csv")) if t0 <= float(x["t"]) <= t1]
    if len(pts) < 2:
        return None
    E = sum((b[0] - a[0]) * (a[1] + b[1]) / 2 for a, b in zip(pts, pts[1:]))
    return dict(E=E, T=t1 - t0, tok=r.get("total_output_tokens"))

edp = lambda m: m["E"] * m["T"]
levels = sorted(int(p.name.split("_")[-1]) for p in (ROOT / CFG["static"]).glob("sustrel_*") if p.name.split("_")[-1] != "100")
rows = []
h7root = ROOT / CFG["h7"]
for d in sorted(h7root.iterdir()) if h7root.exists() else []:
    sh = d.name
    if sh.startswith("dummy") or not d.is_dir():
        continue
    h7 = load(d); base = load(ROOT / CFG["base"] / sh)
    if not h7 or not base:
        continue
    s = json.load(open(d / "h7_summary.json")) if (d / "h7_summary.json").exists() else {}
    st = {lv: load(ROOT / CFG["static"] / f"sustrel_{lv}/2B" / sh) for lv in levels}
    st = {k: v for k, v in st.items() if v}
    h5 = load(ROOT / CFG["h5"] / sh) if CFG["h5"] else None
    po = load(ROOT / CFG["po"] / sh) if CFG["po"] else None
    bw = min(st, key=lambda k: edp(st[k])) if st else None
    r = dict(shape=sh, dec_pct=s.get("decode_pct_of_max"), dec_mhz=s.get("decode_mhz"), dec_state=s.get("decode_state"),
             dec_pairs=s.get("decode_pairs"), dec_rejects=s.get("decode_rejects"), dec_moves=s.get("decode_moves"),
             pf_mode=s.get("prefill_mode"), pf_pct=s.get("prefill_pct_of_max"), pf_pairs=s.get("prefill_pairs"),
             D=s.get("D"), samp_frac=s.get("sampling_frac_gen"), at100=s.get("at100_frac"),
             duration_s=round(h7["T"], 2), energy_j=round(h7["E"], 1), power_w=round(h7["E"] / h7["T"], 1),
             j_per_token=round(h7["E"] / h7["tok"], 5) if h7["tok"] else "",
             dE_vs_base_pct=round(100 * (h7["E"] / base["E"] - 1), 2), dT_vs_base_pct=round(100 * (h7["T"] / base["T"] - 1), 2),
             dEDP_vs_base_pct=round(100 * (edp(h7) / edp(base) - 1), 2))
    for lv in levels:
        r[f"dEDP_vs_s{lv}_pct"] = round(100 * (edp(h7) / edp(st[lv]) - 1), 2) if lv in st else ""
    r.update(best_static_pct=bw, best_static_mhz=round(bw * CFG["maxc"] / 100) if bw else "",
             best_static_dEDP_vs_base_pct=round(100 * (edp(st[bw]) / edp(base) - 1), 2) if bw else "",
             dEDP_vs_best_static_pct=round(100 * (edp(h7) / edp(st[bw]) - 1), 2) if bw else "",
             dEDP_vs_h5_pct=round(100 * (edp(h7) / edp(h5) - 1), 2) if h5 else "",
             dEDP_vs_po_pct=round(100 * (edp(h7) / edp(po) - 1), 2) if po else "")
    rows.append(r)
if rows:
    with open(OUT / f"h7_vs_static_{SRV}.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0])); w.writeheader(); w.writerows(rows)
    keys = ["shape", "dec_pct", "dec_mhz", "dec_pairs", "pf_pct", "samp_frac", "dEDP_vs_base_pct", "best_static_pct",
            "dEDP_vs_best_static_pct", "dEDP_vs_h5_pct", "dEDP_vs_po_pct"]
    print("| " + " | ".join(keys) + " |"); print("|" + "---|" * len(keys))
    for r in rows:
        print("| " + " | ".join(str(r[k]) for k in keys) + " |")
    med = lambda k: sorted(float(r[k]) for r in rows if r[k] != "")[len([r for r in rows if r[k] != ""]) // 2] if any(r[k] != "" for r in rows) else None
    print(f"\nshapes {len(rows)}; median dEDP vs base {med('dEDP_vs_base_pct')}%, vs best static {med('dEDP_vs_best_static_pct')}%, "
          f"vs h5 {med('dEDP_vs_h5_pct')}%, vs po {med('dEDP_vs_po_pct')}%")
else:
    print(f"no scored h7 runs under {h7root}")
