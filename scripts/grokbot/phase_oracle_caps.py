#!/usr/bin/env python3
"""des02 / apl21 Qwen3.5-2B: per-shape best PREFILL cap and best DECODE cap from the existing
static runs. No new runs.  PO_SERVER=des02 (default): static_des02_v2 (+ ratio_logs_des02 observe-only run as the
100% level), max 3150 MHz.  PO_SERVER=apl21: static_apl21_v2 sustrel_100..60 (100% is its own campaign arm),
max 2430 MHz (RTX PRO 6000 Blackwell).

Generation window only (bench energy.start_time..end_time), energy = trapezoid of nvml.csv power.
Phase split per run:
  time   : exact, from the hook steps.csv (step i lasts t[i+1]-t[i]); a step is prefill when
           prefill_tokens/total_tokens > 0.1 (same rule as h5, FLYDVFS_H5_RATIO).
  energy : regression of the 100 ms NVML power on the prefill time share of each interval,
           P = Pd + (Pp - Pd) * share, with the sensor lag (0..0.4 s) that fits best;
           E_pf = Pp * T_pf, E_dec = E_total - E_pf (totals stay exact).
Oracle: EDP(cp, cd) = (E_pf(cp) + E_dec(cd)) * (T_pf(cp) + T_dec(cd)), minimized over the grid
{60..95 step 5, 100} of % of MAX clock (3150 MHz). Switching transients are ignored.
Also reports prefill wave lengths (h5 wave rule, 0.3 s gap): a prefill cap can only be applied
when waves are longer than the clock-follow latency (about 0.3 s on the 4070 Ti, D about 1-1.6 s).
"""
import csv, json, math, os, statistics as st, sys
from pathlib import Path
ROOT = Path(os.environ.get("FLYDVFS_ROOT", os.path.expanduser("~/fly-dvfs-grokbot")))
SERVER = os.environ.get("PO_SERVER", "des02")
assert SERVER in ("des02", "apl21"), SERVER
OUT = Path(os.environ.get("PO_OUT", f"/tmp/{SERVER}_phase_oracle")); OUT.mkdir(parents=True, exist_ok=True)
MAXC = {"des02": 3150, "apl21": 2430}[SERVER]
LEVELS = [60, 65, 70, 75, 80, 85, 90, 95, 100]
SHAPES = [f"alpaca_b{b}" for b in (8, 16, 32, 64, 128, 256)] + ["alpaca_b256_o2000"] + \
         [f"longbench_b{b}" for b in (8, 16, 32, 64, 128, 256)] + ["longbench_b256_o2000"]
RATIO = 0.1; GAP = 0.3

def rundir(sh, lv):
    if SERVER == "apl21":
        return ROOT / f"static_apl21_v2/sustrel_{lv}/2B" / sh
    return ROOT / ("ratio_logs_des02/2B" if lv == 100 else f"static_des02_v2/sustrel_{lv}/2B") / sh

def load(d):
    js = sorted(d.glob("bench/**/batch_*_result.json"))
    if not js or not (d / "steps.csv").exists():
        return None
    e = json.load(open(js[-1]))["energy"]; t0, t1 = float(e["start_time"]), float(e["end_time"])
    nv = [(float(r["t"]), float(r["power_w"])) for r in csv.DictReader(open(d / "nvml.csv"))]
    nv = [p for p in nv if t0 - 1 <= p[0] <= t1 + 1]
    st_ = [(float(r["t"]), float(r["prefill_ratio"])) for r in csv.DictReader(open(d / "steps.csv"))]
    st_ = [s for s in st_ if t0 <= s[0] <= t1]
    # step intervals clipped to window
    iv = []
    for (ta, ra), (tb, _) in zip(st_, st_[1:]):
        iv.append((ta, tb, ra > RATIO))
    if st_:
        iv.append((st_[-1][0], t1, False))
        if st_[0][0] > t0:
            iv.insert(0, (t0, st_[0][0], False))   # window head before first step: idle/decode
    T = t1 - t0
    Tpf = sum(b - a for a, b, p in iv if p); Tdec = T - Tpf
    # waves (h5 rule)
    waves = []; on = False; w0 = last = 0.0
    for a, b, p in iv:
        if p:
            if not on: on, w0 = True, a
            last = b
        elif on and a - last >= GAP:
            on = False; waves.append(last - w0)
    if on: waves.append(last - w0)
    # energy total
    pts = [p for p in nv if t0 <= p[0] <= t1]
    E = sum((q[0] - p[0]) * (p[1] + q[1]) / 2 for p, q in zip(pts, pts[1:]))
    # prefill share per nvml interval with lag
    pf_iv = [(a, b) for a, b, p in iv if p]
    def share(lo, hi, j0):
        s = 0.0; j = j0
        while j < len(pf_iv) and pf_iv[j][0] < hi:
            a, b = pf_iv[j]; s += max(0.0, min(b, hi) - max(a, lo)); j += 1
        return s / (hi - lo)
    best = None
    for lag in (0.0, 0.1, 0.2, 0.3, 0.4):
        X = []; Y = []; j0 = 0
        for p, q in zip(pts, pts[1:]):
            lo, hi = p[0] - lag, q[0] - lag
            if hi <= lo: continue
            while j0 < len(pf_iv) and pf_iv[j0][1] <= lo: j0 += 1
            X.append(share(lo, hi, j0)); Y.append((p[1] + q[1]) / 2)
        n = len(X); mx = sum(X) / n; my = sum(Y) / n
        sxx = sum((x - mx) ** 2 for x in X); sxy = sum((x - mx) * (y - my) for x, y in zip(X, Y))
        syy = sum((y - my) ** 2 for y in Y)
        if sxx < 1e-9:
            slope = 0.0; r2 = 0.0
        else:
            slope = sxy / sxx; r2 = sxy * sxy / (sxx * syy) if syy > 0 else 0.0
        Pd = my - slope * mx; Pp = Pd + slope
        if best is None or r2 > best[0]:
            best = (r2, lag, Pd, Pp)
    r2, lag, Pd, Pp = best
    if Tpf < 0.5 or not (0 < Pp < 1000):   # too little prefill to fit: use mean power for both phases
        Pp = E / T; fit = "mean"
    else:
        fit = "regr"
    Epf = min(Pp * Tpf, E); Edec = E - Epf
    return dict(T=T, Tpf=Tpf, Tdec=Tdec, E=E, Epf=Epf, Edec=Edec, Pp=Pp, Pd=Edec / Tdec if Tdec else None,
                r2=r2, lag=lag, fit=fit, waves=waves)

rows = []; per = []
for sh in SHAPES:
    M = {}
    for lv in LEVELS:
        m = load(rundir(sh, lv))
        if m: M[lv] = m
        if m:
            per.append(dict(shape=sh, level=lv, mhz=round(lv * MAXC / 100), T=round(m["T"], 2), Tpf=round(m["Tpf"], 2),
                            Tdec=round(m["Tdec"], 2), E=round(m["E"], 1), Epf=round(m["Epf"], 1), Edec=round(m["Edec"], 1),
                            Pp=round(m["Pp"], 1), Pd=round(m["Pd"], 1) if m["Pd"] else "", r2=round(m["r2"], 3), lag=m["lag"], fit=m["fit"],
                            n_waves=len(m["waves"]), med_wave=round(st.median(m["waves"]), 3) if m["waves"] else 0,
                            p90_wave=round(sorted(m["waves"])[int(0.9 * (len(m["waves"]) - 1))], 3) if m["waves"] else 0,
                            wave_time_ge1s=round(sum(w for w in m["waves"] if w >= 1.0), 1)))
    if 100 not in M:
        print("missing baseline", sh); continue
    base = M[100]["E"] * M[100]["T"]
    whole = {lv: M[lv]["E"] * M[lv]["T"] for lv in M}
    bw = min(whole, key=whole.get)
    best = None
    for cp in M:
        for cd in M:
            E = M[cp]["Epf"] + M[cd]["Edec"]; T = M[cp]["Tpf"] + M[cd]["Tdec"]
            if best is None or E * T < best[0]:
                best = (E * T, cp, cd, E, T)
    edp, cp, cd, E, T = best
    # decode-only and prefill-only optima (other phase at whole-run best)
    cd_only = min(M, key=lambda c: (M[bw]["Epf"] + M[c]["Edec"]) * (M[bw]["Tpf"] + M[c]["Tdec"]))
    cp_only = min(M, key=lambda c: (M[c]["Epf"] + M[bw]["Edec"]) * (M[c]["Tpf"] + M[bw]["Tdec"]))
    m100 = M[100]; wv = m100["waves"]
    rows.append(dict(shape=sh, pf_time_share_pct=round(100 * m100["Tpf"] / m100["T"], 1),
                     n_waves=len(wv), med_wave_s=round(st.median(wv), 3) if wv else 0,
                     wave_time_ge1s_pct=round(100 * sum(w for w in wv if w >= 1.0) / m100["T"], 1),
                     whole_best_pct=bw, whole_best_mhz=round(bw * MAXC / 100), whole_best_dEDP=round(100 * (whole[bw] / base - 1), 2),
                     oracle_pf_pct=cp, oracle_pf_mhz=round(cp * MAXC / 100), oracle_dec_pct=cd, oracle_dec_mhz=round(cd * MAXC / 100),
                     oracle_dEDP_est=round(100 * (edp / base - 1), 2), oracle_vs_whole_best_est=round(100 * (edp / whole[bw] - 1), 2),
                     pf_best_at_dec_whole=cp_only, dec_best_at_pf_whole=cd_only,
                     Pp_100=round(m100["Pp"], 1), Pd_100=round(m100["Pd"], 1), fit_100=m100["fit"], r2_100=round(m100["r2"], 3)))
for name, data in (("phase_oracle_caps.csv", rows), ("phase_split_per_run.csv", per)):
    with open(OUT / name, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(data[0].keys())); w.writeheader(); w.writerows(data)
for r in rows:
    print(r)
