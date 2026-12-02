#!/usr/bin/env python3
"""Score apl21 (RTX PRO 6000 Blackwell) phase-oracle runs (po_logs_apl21) vs baseline (static_apl21_v2/sustrel_100),
the best whole-run static cap (static_apl21_v2 sustrel_95..60), static 90% and the h5 run (h5_logs_apl21).
Generation window only: energy = trapezoid of nvml.csv power over bench energy.start_time..end_time (NOT the controller
counter); EDP = energy x duration. Caps in MHz and % of MAX 2430. Dummies excluded. Read-only on the logs.
usage: score_po_apl21.py [OUT_DIR]   (default /tmp/apl21_po_score)"""
import csv, json, os, statistics as st, sys
from pathlib import Path
ROOT = Path(os.environ.get("FLYDVFS_ROOT", os.path.expanduser("~/fly-dvfs-grokbot")))
OUT = Path(sys.argv[1] if len(sys.argv) > 1 else "/tmp/apl21_po_score"); OUT.mkdir(parents=True, exist_ok=True)
MAXC = 2430; LEVELS = (95, 90, 85, 80, 75, 70, 65, 60)
SHAPES = [f"alpaca_b{b}" for b in (8, 16, 32, 64, 128, 256)] + ["alpaca_b256_o2000"] + \
         [f"longbench_b{b}" for b in (8, 16, 32, 64, 128, 256)] + ["longbench_b256_o2000"]

def load(d):
    d = Path(d); js = sorted(d.glob("bench/**/batch_*_result.json"))
    if not js or not (d / "nvml.csv").exists():
        return None
    r = json.load(open(js[-1])); e = r["energy"]; t0, t1 = float(e["start_time"]), float(e["end_time"])
    pts = [(float(x["t"]), float(x["power_w"])) for x in csv.DictReader(open(d / "nvml.csv")) if t0 <= float(x["t"]) <= t1]
    E = sum((b[0] - a[0]) * (a[1] + b[1]) / 2 for a, b in zip(pts, pts[1:]))
    return dict(E=E, T=t1 - t0, tok=r.get("total_output_tokens"), n=len(pts), benchE=e.get("gpu_energy_j"))

edp = lambda m: m["E"] * m["T"]
pc = lambda a, b: round(100 * (a / b - 1), 2)
med = lambda xs: st.median(xs) if xs else None
rows = []; anomalies = []
for sh in SHAPES:
    po = load(ROOT / "po_logs_apl21/2B" / sh); base = load(ROOT / "static_apl21_v2/sustrel_100/2B" / sh)
    h5 = load(ROOT / "h5_logs_apl21/2B" / sh)
    stt = {lv: load(ROOT / f"static_apl21_v2/sustrel_{lv}/2B" / sh) for lv in LEVELS}; stt = {k: v for k, v in stt.items() if v}
    if not po or not base or not stt:
        anomalies.append(f"{sh}: missing data po={bool(po)} base={bool(base)} static={len(stt)}"); continue
    summ = json.load(open(ROOT / "po_logs_apl21/2B" / sh / "po_summary.json"))
    hs = json.load(open(ROOT / "h5_logs_apl21/2B" / sh / "h5_summary.json")) if (ROOT / "h5_logs_apl21/2B" / sh / "h5_summary.json").exists() else {}
    bw = min(stt, key=lambda k: edp(stt[k])); s90 = stt[90]
    ph = summ.get("phase_time_s") or {}; tot = (ph.get("prefill", 0) + ph.get("decode", 0)) or 1
    h5mhz = round(hs["decode_level"] * hs["sustained_mhz"]) if hs.get("decode_level") and hs.get("sustained_mhz") else None
    r = dict(shape=sh, pf_pct=summ["pf_pct"], pf_mhz=summ["pf_mhz"], dec_pct=summ["dec_pct"], dec_mhz=summ["dec_mhz"],
             switches=summ.get("switches"), waves=summ.get("n_waves"), median_wave_s=summ.get("median_wave_s"),
             prefill_time_pct=round(100 * ph.get("prefill", 0) / tot, 1), rc=summ.get("rc"),
             po_duration_s=round(po["T"], 2), po_energy_j=round(po["E"], 1), po_power_w=round(po["E"] / po["T"], 1),
             po_j_per_token=round(po["E"] / po["tok"], 5) if po["tok"] else "", po_edp=round(edp(po)),
             base_duration_s=round(base["T"], 2), base_energy_j=round(base["E"], 1), base_edp=round(edp(base)),
             po_dEDP_vs_base=pc(edp(po), edp(base)), po_dE_vs_base=pc(po["E"], base["E"]), po_dT_vs_base=pc(po["T"], base["T"]),
             best_static_pct=bw, best_static_mhz=round(bw * MAXC / 100), best_static_edp=round(edp(stt[bw])),
             best_static_duration_s=round(stt[bw]["T"], 2), best_static_energy_j=round(stt[bw]["E"], 1),
             best_static_dEDP_vs_base=pc(edp(stt[bw]), edp(base)),
             po_dEDP_vs_best_static=pc(edp(po), edp(stt[bw])), po_dE_vs_best_static=pc(po["E"], stt[bw]["E"]), po_dT_vs_best_static=pc(po["T"], stt[bw]["T"]),
             s90_dEDP_vs_base=pc(edp(s90), edp(base)), po_dEDP_vs_s90=pc(edp(po), edp(s90)),
             po_dE_vs_s90=pc(po["E"], s90["E"]), po_dT_vs_s90=pc(po["T"], s90["T"]))
    if h5:
        r.update(h5_decode_level=hs.get("decode_level"), h5_state=hs.get("decode_state"), h5_cap_mhz=h5mhz,
                 h5_cap_pct_max=round(100 * h5mhz / MAXC, 1) if h5mhz else "", h5_duration_s=round(h5["T"], 2), h5_energy_j=round(h5["E"], 1),
                 h5_dEDP_vs_base=pc(edp(h5), edp(base)), po_dEDP_vs_h5=pc(edp(po), edp(h5)),
                 po_dE_vs_h5=pc(po["E"], h5["E"]), po_dT_vs_h5=pc(po["T"], h5["T"]))
    # anomalies
    if summ.get("rc") != 0: anomalies.append(f"{sh}: rc={summ.get('rc')}")
    if (summ.get("switches") or 0) < 1: anomalies.append(f"{sh}: no switches")
    if r["po_dEDP_vs_best_static"] > 2.0: anomalies.append(f"{sh}: PO worse than best static ({bw}%) by {r['po_dEDP_vs_best_static']:+.2f}%")
    if r["po_dEDP_vs_best_static"] < -2.0: anomalies.append(f"{sh}: PO better than best static by {r['po_dEDP_vs_best_static']:+.2f}% (>2 pp; check noise)")
    if po["tok"] and base["tok"] and abs(po["tok"] / base["tok"] - 1) > 0.02: anomalies.append(f"{sh}: tokens differ vs baseline {pc(po['tok'], base['tok']):+.2f}%")
    if abs(po["E"] / po["benchE"] - 1) > 0.02 if po["benchE"] else False: anomalies.append(f"{sh}: nvml trap vs bench energy differ {pc(po['E'], po['benchE']):+.2f}%")
    rows.append(r)
cols = list(dict.fromkeys(k for r in rows for k in r))
with open(OUT / "po_vs_static.csv", "w", newline="") as f:
    w = csv.DictWriter(f, fieldnames=cols); w.writeheader(); w.writerows(rows)
keys = ["po_dEDP_vs_base", "po_dE_vs_base", "po_dT_vs_base", "best_static_dEDP_vs_base", "s90_dEDP_vs_base", "po_dEDP_vs_best_static",
        "po_dE_vs_best_static", "po_dT_vs_best_static", "po_dEDP_vs_s90", "po_dE_vs_s90", "po_dT_vs_s90", "h5_dEDP_vs_base", "po_dEDP_vs_h5", "po_dE_vs_h5", "po_dT_vs_h5",
        "po_duration_s", "po_energy_j", "po_power_w", "po_j_per_token", "base_duration_s", "base_energy_j", "best_static_duration_s", "best_static_energy_j"]
summary = {k: {"median": med([r[k] for r in rows if r.get(k) not in (None, "")]),
               "mean": st.mean([r[k] for r in rows if r.get(k) not in (None, "")])} for k in keys}
wins = lambda k: sum(1 for r in rows if r.get(k) not in (None, "") and r[k] < 0)
summary["n_shapes"] = len(rows); summary["po_beats_best_static_n"] = wins("po_dEDP_vs_best_static")
summary["po_beats_s90_n"] = wins("po_dEDP_vs_s90"); summary["po_beats_h5_n"] = wins("po_dEDP_vs_h5")
json.dump(dict(summary=summary, anomalies=anomalies), open(OUT / "summary.json", "w"), indent=1)
print(json.dumps(dict(summary=summary, anomalies=anomalies), indent=1))
