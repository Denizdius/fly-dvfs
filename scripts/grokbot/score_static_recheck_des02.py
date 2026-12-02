#!/usr/bin/env python3
"""Score the des02 static recheck vs the old static, old baseline, and old PO.

Generation window only: energy = trapezoid of nvml.csv power over
bench energy.start_time..end_time; EDP = energy x duration.

usage: score_static_recheck_des02.py [OUT_DIR]
  default OUT_DIR /tmp/des02_static_recheck_score
"""
import csv, json, os, sys
from pathlib import Path

ROOT = Path(os.environ.get("FLYDVFS_ROOT", os.path.expanduser("~/fly-dvfs-grokbot")))
OUT = Path(sys.argv[1] if len(sys.argv) > 1 else "/tmp/des02_static_recheck_score")
OUT.mkdir(parents=True, exist_ok=True)
NEW = ROOT / "static_recheck_des02/2B"

# shape -> (static pct, po pf, po dec, has_fresh_100)
SHAPES = [
    ("alpaca_b16", 70, 75, 70, True),
    ("alpaca_b256_o2000", 75, 70, 75, False),
    ("longbench_b16", 75, 75, 65, False),
]


def load(d):
    d = Path(d)
    js = sorted(d.glob("bench/**/batch_*_result.json"))
    if not js or not (d / "nvml.csv").exists():
        return None
    r = json.load(open(js[-1]))
    e = r["energy"]
    t0, t1 = float(e["start_time"]), float(e["end_time"])
    pts = [(float(x["t"]), float(x["power_w"])) for x in csv.DictReader(open(d / "nvml.csv")) if t0 <= float(x["t"]) <= t1]
    if len(pts) < 2:
        return None
    E = sum((b[0] - a[0]) * (a[1] + b[1]) / 2 for a, b in zip(pts, pts[1:]))
    return dict(E=E, T=t1 - t0, tok=r.get("total_output_tokens"))


def dlt(new, old, key):
    if not new or not old or old[key] == 0:
        return ""
    return round(100 * (new[key] / old[key] - 1), 2)


def edp(m):
    return m["E"] * m["T"] if m else None


def d_edp(new, old):
    if not new or not old:
        return ""
    return round(100 * (edp(new) / edp(old) - 1), 2)


rows = []
for sh, spct, pf, dc, has100 in SHAPES:
    nstat = load(NEW / sh / f"static{spct}")
    npo = load(NEW / sh / f"po_{pf}_{dc}")
    nbase = load(NEW / sh / "base100") if has100 else None
    ostat = load(ROOT / f"static_des02_v2/sustrel_{spct}/2B" / sh)
    obase = load(ROOT / "ratio_logs_des02/2B" / sh)
    opo = load(ROOT / "po_logs_des02/2B" / sh)
    r = dict(
        shape=sh,
        static_pct=spct,
        po_pf=pf,
        po_dec=dc,
        new_static_E=round(nstat["E"], 1) if nstat else "",
        new_static_T=round(nstat["T"], 2) if nstat else "",
        old_static_E=round(ostat["E"], 1) if ostat else "",
        old_static_T=round(ostat["T"], 2) if ostat else "",
        dE_new_static_vs_old=dlt(nstat, ostat, "E"),
        dT_new_static_vs_old=dlt(nstat, ostat, "T"),
        dEDP_new_static_vs_old=d_edp(nstat, ostat),
        new_po_E=round(npo["E"], 1) if npo else "",
        new_po_T=round(npo["T"], 2) if npo else "",
        dE_new_po_vs_new_static=dlt(npo, nstat, "E"),
        dT_new_po_vs_new_static=dlt(npo, nstat, "T"),
        dEDP_new_po_vs_new_static=d_edp(npo, nstat),
        dEDP_old_po_vs_old_static=d_edp(opo, ostat),
        dEDP_new_po_vs_old_static=d_edp(npo, ostat),
        new_base_E=round(nbase["E"], 1) if nbase else "",
        new_base_T=round(nbase["T"], 2) if nbase else "",
        old_base_E=round(obase["E"], 1) if obase else "",
        old_base_T=round(obase["T"], 2) if obase else "",
        dE_new_base_vs_old=dlt(nbase, obase, "E") if nbase else "",
        dT_new_base_vs_old=dlt(nbase, obase, "T") if nbase else "",
        dEDP_new_base_vs_old=d_edp(nbase, obase) if nbase else "",
        dEDP_old_static_vs_old_base=d_edp(ostat, obase),
        dEDP_new_static_vs_old_base=d_edp(nstat, obase),
        dEDP_new_static_vs_new_base=d_edp(nstat, nbase) if nbase else "",
        dEDP_new_po_vs_old_base=d_edp(npo, obase),
        dEDP_new_po_vs_new_base=d_edp(npo, nbase) if nbase else "",
    )
    rows.append(r)

with open(OUT / "recheck_vs_old.csv", "w", newline="") as f:
    w = csv.DictWriter(f, fieldnames=list(rows[0]))
    w.writeheader()
    w.writerows(rows)

# markdown tables
md = []
md.append("# des02 static recheck (generation-window EDP, 4070 Ti, caps % of 3150 MHz)")
md.append("")
md.append("Energy = trapezoid of nvml.csv over bench energy.start_time..end_time; EDP = E × T.")
md.append("Negative Δ means the first named run is better (lower EDP / energy / duration).")
md.append("")
md.append("## New static vs old static")
md.append("")
md.append("| shape | cap | new E (J) | old E (J) | ΔE | new T (s) | old T (s) | ΔT | ΔEDP |")
md.append("|---|---:|---:|---:|---:|---:|---:|---:|---:|")
for r in rows:
    md.append(
        f"| {r['shape']} | {r['static_pct']}% | {r['new_static_E']} | {r['old_static_E']} | "
        f"{r['dE_new_static_vs_old']}% | {r['new_static_T']} | {r['old_static_T']} | "
        f"{r['dT_new_static_vs_old']}% | {r['dEDP_new_static_vs_old']}% |"
    )
md.append("")
md.append("## New PO vs new static (same session)  —  and old PO vs old static (for reference)")
md.append("")
md.append("| shape | PO pf/dec | new PO E | new st E | ΔE | new PO T | new st T | ΔT | ΔEDP new PO vs new st | old ΔEDP PO vs st |")
md.append("|---|---|---:|---:|---:|---:|---:|---:|---:|---:|")
for r in rows:
    md.append(
        f"| {r['shape']} | {r['po_pf']}/{r['po_dec']} | {r['new_po_E']} | {r['new_static_E']} | "
        f"{r['dE_new_po_vs_new_static']}% | {r['new_po_T']} | {r['new_static_T']} | "
        f"{r['dT_new_po_vs_new_static']}% | {r['dEDP_new_po_vs_new_static']}% | {r['dEDP_old_po_vs_old_static']}% |"
    )
md.append("")
md.append("## New baseline vs old baseline (fresh 100% only on alpaca_b16)")
md.append("")
md.append("| shape | new E (J) | old E (J) | ΔE | new T (s) | old T (s) | ΔT | ΔEDP |")
md.append("|---|---:|---:|---:|---:|---:|---:|---:|")
for r in rows:
    if r["new_base_E"] == "":
        md.append(f"| {r['shape']} | — (reused old baseline) | {r['old_base_E']} | | {r['old_base_T']} | | | |")
    else:
        md.append(
            f"| {r['shape']} | {r['new_base_E']} | {r['old_base_E']} | {r['dE_new_base_vs_old']}% | "
            f"{r['new_base_T']} | {r['old_base_T']} | {r['dT_new_base_vs_old']}% | {r['dEDP_new_base_vs_old']}% |"
        )
md.append("")
(OUT / "recheck_tables.md").write_text("\n".join(md) + "\n")
print("\n".join(md))
