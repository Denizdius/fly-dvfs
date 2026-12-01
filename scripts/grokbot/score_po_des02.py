#!/usr/bin/env python3
"""Score des02 phase-oracle runs (po_logs_des02) vs the observe-only baseline (ratio_logs_des02) and the
whole-run static caps (static_des02_v2). Generation window only: energy = trapezoid of nvml.csv power over
bench energy.start_time..end_time; EDP = energy x duration. Caps reported in MHz and % of MAX (3150).
usage: score_po_des02.py [OUT_DIR]   (default /tmp/des02_po_score; read-only on the logs)"""
import csv, json, os, sys
from pathlib import Path
ROOT = Path(os.environ.get("FLYDVFS_ROOT", os.path.expanduser("~/fly-dvfs-grokbot")))
OUT = Path(sys.argv[1] if len(sys.argv) > 1 else "/tmp/des02_po_score"); OUT.mkdir(parents=True, exist_ok=True)
MAXC = 3150; LEVELS = (60, 65, 70, 75, 80, 85, 90, 95)

def load(d):
    js = sorted(Path(d).glob("bench/**/batch_*_result.json"))
    if not js:
        return None
    r = json.load(open(js[-1])); e = r["energy"]; t0, t1 = float(e["start_time"]), float(e["end_time"])
    pts = [(float(x["t"]), float(x["power_w"])) for x in csv.DictReader(open(Path(d) / "nvml.csv")) if t0 <= float(x["t"]) <= t1]
    E = sum((b[0] - a[0]) * (a[1] + b[1]) / 2 for a, b in zip(pts, pts[1:]))
    return dict(E=E, T=t1 - t0, tok=r.get("total_output_tokens"))

rows = []
for d in sorted((ROOT / "po_logs_des02/2B").iterdir()):
    sh = d.name
    if sh.startswith("dummy") or not d.is_dir():
        continue
    po = load(d); base = load(ROOT / "ratio_logs_des02/2B" / sh)
    if not po or not base:
        continue
    summ = json.load(open(d / "po_summary.json")) if (d / "po_summary.json").exists() else {}
    st = {lv: load(ROOT / f"static_des02_v2/sustrel_{lv}/2B" / sh) for lv in LEVELS}
    st = {k: v for k, v in st.items() if v}
    bw = min(st, key=lambda k: st[k]["E"] * st[k]["T"])
    edp = lambda m: m["E"] * m["T"]
    rows.append(dict(shape=sh, pf_pct=summ.get("pf_pct"), pf_mhz=summ.get("pf_mhz"), dec_pct=summ.get("dec_pct"), dec_mhz=summ.get("dec_mhz"),
                     switches=summ.get("switches"), duration_s=round(po["T"], 2), energy_j=round(po["E"], 1),
                     power_w=round(po["E"] / po["T"], 1), j_per_token=round(po["E"] / po["tok"], 5) if po["tok"] else "",
                     dEDP_vs_base_pct=round(100 * (edp(po) / edp(base) - 1), 2),
                     best_static_pct=bw, best_static_mhz=round(bw * MAXC / 100),
                     dEDP_vs_best_static_pct=round(100 * (edp(po) / edp(st[bw]) - 1), 2),
                     dE_vs_best_static_pct=round(100 * (po["E"] / st[bw]["E"] - 1), 2),
                     dT_vs_best_static_pct=round(100 * (po["T"] / st[bw]["T"] - 1), 2)))
if rows:
    with open(OUT / "po_vs_static.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0])); w.writeheader(); w.writerows(rows)
for r in rows:
    print(r)
