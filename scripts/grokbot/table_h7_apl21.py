#!/usr/bin/env python3
"""Markdown table + medians from score_h7.py's csv (apl21). usage: table_h7_apl21.py CSV OUT_MD"""
import csv, sys, statistics as st
rows = list(csv.DictReader(open(sys.argv[1])))
f = lambda r, k: float(r[k]) if r[k] not in ("", "None") else None
def pf(r):
    return f"{r['pf_pct']}% sep" if r["pf_mode"] == "separate" else "shared"
L = ["| shape | dec % (MHz) | pf | state | pairs/rej/moves | samp % | D s | dur s | E J | W | J/tok | dEDP vs base | best static % (dEDP) | vs best static | vs s90 | vs h5 | vs PO |", "|" + "---|" * 17]
for r in rows:
    L.append(f"| {r['shape']} | {float(r['dec_pct']):.1f} ({r['dec_mhz']}) | {pf(r)} | {r['dec_state']} | {r['dec_pairs']}/{r['dec_rejects']}/{r['dec_moves']} | {100*float(r['samp_frac']):.1f} | {r['D']} | {r['duration_s']} | {float(r['energy_j']):.0f} | {r['power_w']} | {r['j_per_token']} | {r['dEDP_vs_base_pct']} | {r['best_static_pct']} ({r['best_static_dEDP_vs_base_pct']}) | {r['dEDP_vs_best_static_pct']} | {r['dEDP_vs_s90_pct']} | {r['dEDP_vs_h5_pct']} | {r['dEDP_vs_po_pct']} |")
def m(k):
    v = [f(r, k) for r in rows if f(r, k) is not None]
    return f"{st.median(v):+.2f} (mean {st.mean(v):+.2f})"
L += ["", f"shapes scored: {len(rows)}"]
for k, n in [("dEDP_vs_base_pct", "dEDP vs baseline"), ("dE_vs_base_pct", "dE vs baseline"), ("dT_vs_base_pct", "dT vs baseline"),
             ("best_static_dEDP_vs_base_pct", "best static dEDP vs baseline"), ("dEDP_vs_best_static_pct", "h7 vs best static"),
             ("dEDP_vs_s90_pct", "h7 vs static 90%"), ("dEDP_vs_h5_pct", "h7 vs h5"), ("dEDP_vs_po_pct", "h7 vs PO")]:
    L.append(f"- {n}: median {m(k)}")
for k, n in [("duration_s", "duration s"), ("energy_j", "energy J"), ("power_w", "power W"), ("j_per_token", "J/token")]:
    L.append(f"- h7 median {n}: {st.median(f(r,k) for r in rows):.4g}")
for k, n in [("dEDP_vs_best_static_pct", "best static"), ("dEDP_vs_s90_pct", "static 90%"), ("dEDP_vs_h5_pct", "h5"), ("dEDP_vs_po_pct", "PO")]:
    L.append(f"- h7 beats {n} on {sum(1 for r in rows if f(r,k) < 0)}/{len(rows)}")
L.append(f"- shapes still at 90% start cap: {sum(1 for r in rows if float(r['dec_pct'])==90)}/{len(rows)}; never searched (0 pairs): {sum(1 for r in rows if r['dec_pairs']=='0')}; settled: {sum(1 for r in rows if r['dec_state']=='settled')}; moved below 90%: {sum(1 for r in rows if float(r['dec_pct'])<90)}")
open(sys.argv[2], "w").write("\n".join(L) + "\n"); print("\n".join(L))
