#!/usr/bin/env python3
"""Score the apl21 LongBench prefill-cap sweep (lbsweep_logs_apl21). Read-only on the logs.
Generation window only: energy = trapezoid of nvml.csv power over bench energy.start_time..end_time, duration = end-start, EDP = E x T.
Per arm vs: uncapped baseline (static_apl21_v2/sustrel_100; no same-session baseline exists), the shape's best static cap, the same-session pf==dec arm,
the earlier phase-oracle arm (po_logs_apl21), static 90%.   usage: score_lbsweep_apl21.py [OUT_DIR]"""
import csv, json, os, re, statistics as st, sys
from pathlib import Path
ROOT = Path(os.path.expanduser("~/fly-dvfs-grokbot")); OUT = Path(sys.argv[1] if len(sys.argv) > 1 else "/tmp/apl21_lbsweep_score"); OUT.mkdir(parents=True, exist_ok=True)
SW = ROOT / "lbsweep_logs_apl21/2B"; MAXC = 2430
def load(d):
    d = Path(d); js = sorted(d.glob("bench/**/batch_*_result.json"))
    if not js or not (d / "nvml.csv").exists(): return None
    r = json.load(open(js[-1])); e = r["energy"]; t0, t1 = float(e["start_time"]), float(e["end_time"])
    pts = [(float(x["t"]), float(x["power_w"])) for x in csv.DictReader(open(d / "nvml.csv")) if t0 <= float(x["t"]) <= t1]
    if len(pts) < 2: return None
    E = sum((b[0] - a[0]) * (a[1] + b[1]) / 2 for a, b in zip(pts, pts[1:]))
    return dict(E=E, T=t1 - t0, tok=r.get("total_output_tokens"))
edp = lambda m: m["E"] * m["T"]
pc = lambda a, b: round(100 * (a / b - 1), 2)
levels = sorted(int(p.name.split("_")[-1]) for p in (ROOT / "static_apl21_v2").glob("sustrel_*") if p.name.split("_")[-1] != "100")
shapes = ["b8", "b16", "b32", "b64", "b128", "b256", "b256_o2000"]
rows = []; shape_info = {}
for sh in shapes:
    name = f"longbench_{sh}"
    base = load(ROOT / "static_apl21_v2/sustrel_100/2B" / name)
    st_ = {lv: load(ROOT / f"static_apl21_v2/sustrel_{lv}/2B" / name) for lv in levels}; st_ = {k: v for k, v in st_.items() if v}
    bw = min(st_, key=lambda k: edp(st_[k]))
    po = load(ROOT / "po_logs_apl21/2B" / name)
    poarm = (ROOT / "po_logs_apl21/2B" / name / "arm.txt").read_text().strip() if (ROOT / "po_logs_apl21/2B" / name / "arm.txt").exists() else ""
    m = re.search(r"pf_pct=(\S+) dec_pct=(\S+)", poarm); po_pf, po_dec = (float(m.group(1)), float(m.group(2))) if m else (None, None)
    arms = {}
    for pf in (90, 85, 80, 75):
        d = SW / f"{name}_pf{pf}"
        if not d.exists(): continue
        a = json.loads((d / "arm.txt").read_text().replace("pf_pct=", '{"pf":').replace(" dec_pct=", ',"dec":').replace(" max_mhz=", ',"max":') + "}") if False else None
        txt = (d / "arm.txt").read_text(); dec = float(re.search(r"dec_pct=(\S+)", txt).group(1))
        s = json.load(open(d / "po_summary.json")) if (d / "po_summary.json").exists() else {}
        arms[pf] = dict(m=load(d), dec=dec, s=s)
    dec = next(iter(arms.values()))["dec"]
    ctrl = arms.get(int(dec))["m"] if int(dec) in arms else None
    shape_info[sh] = dict(dec=dec, best_static=bw, base=base, bs=st_[bw], po=po, po_pf=po_pf, po_dec=po_dec, ctrl=ctrl)
    for pf, a in arms.items():
        m_ = a["m"]
        if not m_: continue
        s = a["s"]
        r = dict(shape=sh, pf_pct=pf, dec_pct=dec, pf_mhz=s.get("pf_mhz"), dec_mhz=s.get("dec_mhz"), pf_minus_dec=pf - dec, is_static_control=int(pf == dec),
                 switches=s.get("switches"), waves=s.get("n_waves"), duration_s=round(m_["T"], 2), energy_j=round(m_["E"], 1), power_w=round(m_["E"] / m_["T"], 1),
                 j_per_token=round(m_["E"] / m_["tok"], 5) if m_["tok"] else "",
                 dE_vs_base=pc(m_["E"], base["E"]), dT_vs_base=pc(m_["T"], base["T"]), dEDP_vs_base=pc(edp(m_), edp(base)),
                 best_static_pct=bw, best_static_dEDP_vs_base=pc(edp(st_[bw]), edp(base)), dEDP_vs_best_static=pc(edp(m_), edp(st_[bw])),
                 dEDP_vs_ctrl=pc(edp(m_), edp(ctrl)) if ctrl else "", dEDP_vs_s90=pc(edp(m_), edp(st_[90])) if 90 in st_ else "",
                 po_pf=po_pf, po_dec=po_dec, dEDP_vs_po=pc(edp(m_), edp(po)) if po else "")
        rows.append(r)
with open(OUT / "lbsweep_apl21.csv", "w", newline="") as f:
    w = csv.DictWriter(f, fieldnames=list(rows[0])); w.writeheader(); w.writerows(rows)
L = ["| shape | dec % | pf % | pf-dec | sw | dur s | E J | W | J/tok | dEDP vs base | dE | dT | vs best static | vs same-session pf=dec | vs PO (pf/dec) | vs s90 |", "|" + "---|" * 16]
for r in rows:
    mark = " (static ctrl)" if r["is_static_control"] else ""
    L.append(f"| {r['shape']} | {r['dec_pct']:.0f} | {r['pf_pct']}{mark} | {r['pf_minus_dec']:+.0f} | {r['switches']} | {r['duration_s']} | {r['energy_j']:.0f} | {r['power_w']} | {r['j_per_token']} | {r['dEDP_vs_base']} | {r['dE_vs_base']} | {r['dT_vs_base']} | {r['dEDP_vs_best_static']} | {r['dEDP_vs_ctrl']} | {r['dEDP_vs_po']} ({r['po_pf']:.0f}/{r['po_dec']:.0f}) | {r['dEDP_vs_s90']} |")
L += ["", "## Best prefill per shape (lowest EDP of the 4 arms)", "", "| shape | dec % | best pf % | dEDP vs base | vs best static | vs same-session pf=dec | vs PO | EDP spread of the 4 arms (max-min, pp of base) | static best (cap, dEDP vs base) | PO pair (dEDP vs base) |", "|" + "---|" * 10]
best = {}
for sh in shapes:
    rs = [r for r in rows if r["shape"] == sh]; b = min(rs, key=lambda r: r["dEDP_vs_base"]); best[sh] = b
    i = shape_info[sh]; spread = round(max(r["dEDP_vs_base"] for r in rs) - min(r["dEDP_vs_base"] for r in rs), 2)
    L.append(f"| {sh} | {b['dec_pct']:.0f} | {b['pf_pct']} | {b['dEDP_vs_base']} | {b['dEDP_vs_best_static']} | {b['dEDP_vs_ctrl']} | {b['dEDP_vs_po']} | {spread} | {i['best_static']}% ({pc(edp(i['bs']), edp(i['base']))}) | {i['po_pf']:.0f}/{i['po_dec']:.0f} ({pc(edp(i['po']), edp(i['base']))}) |")
med = lambda v: round(st.median(v), 2)
L += ["", "## Median over the 7 shapes by prefill-minus-decode offset and by absolute prefill cap", "",
      "| pf - dec (pp) | n | median dEDP vs base | vs best static | vs same-session pf=dec | vs PO | median dE | median dT | wins vs ctrl |", "|---|---|---|---|---|---|---|---|---|"]
for off in sorted({r["pf_minus_dec"] for r in rows}, reverse=True):
    rs = [r for r in rows if r["pf_minus_dec"] == off]
    L.append(f"| {off:+.0f} | {len(rs)} | {med([r['dEDP_vs_base'] for r in rs])} | {med([r['dEDP_vs_best_static'] for r in rs])} | {med([r['dEDP_vs_ctrl'] for r in rs])} | {med([r['dEDP_vs_po'] for r in rs])} | {med([r['dE_vs_base'] for r in rs])} | {med([r['dT_vs_base'] for r in rs])} | {sum(1 for r in rs if r['dEDP_vs_ctrl'] < 0)}/{len(rs)} |")
L += ["", "| pf % (abs) | n | median dEDP vs base | vs best static | vs same-session pf=dec | vs PO |", "|---|---|---|---|---|---|"]
for pf in (90, 85, 80, 75):
    rs = [r for r in rows if r["pf_pct"] == pf]
    L.append(f"| {pf} | {len(rs)} | {med([r['dEDP_vs_base'] for r in rs])} | {med([r['dEDP_vs_best_static'] for r in rs])} | {med([r['dEDP_vs_ctrl'] for r in rs])} | {med([r['dEDP_vs_po'] for r in rs])} |")
bs = [b for b in best.values()]
L += ["", "## Overall", "",
      f"- Best-pf-per-shape (oracle over 4 arms) median dEDP vs base {med([b['dEDP_vs_base'] for b in bs])}%; best static median {med([pc(edp(shape_info[s]['bs']), edp(shape_info[s]['base'])) for s in shapes])}%; PO median {med([pc(edp(shape_info[s]['po']), edp(shape_info[s]['base'])) for s in shapes])}%; same-session pf=dec control median {med([pc(edp(shape_info[s]['ctrl']), edp(shape_info[s]['base'])) for s in shapes])}%.",
      f"- Best pf per shape: " + ", ".join(f"{s} {b['pf_pct']}/{b['dec_pct']:.0f}" for s, b in best.items()) + ".",
      f"- Median duration of the best arms {med([b['duration_s'] for b in bs])} s, energy {med([b['energy_j'] for b in bs])} J, J/token {med([b['j_per_token'] for b in bs])}; uncapped baseline median duration {med([shape_info[s]['base']['T'] for s in shapes])} s, energy {med([shape_info[s]['base']['E'] for s in shapes])} J."]
(OUT / "table.md").write_text("\n".join(L) + "\n"); print("\n".join(L))
json.dump({s: dict(dec=i["dec"], best_static=i["best_static"], best_pf=best[s]["pf_pct"], po=[i["po_pf"], i["po_dec"]]) for s, i in shape_info.items()}, open(OUT / "summary.json", "w"), indent=1)
