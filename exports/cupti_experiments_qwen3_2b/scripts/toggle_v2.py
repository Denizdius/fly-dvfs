import sys, json, re, datetime as dt
import numpy as np, pandas as pd
import matplotlib; matplotlib.use("Agg")
import matplotlib.pyplot as plt
from scipy import stats

d, tag, gpu = sys.argv[1].rstrip("/") + "/", sys.argv[2], sys.argv[3]
out = sys.argv[4] if len(sys.argv) > 4 else "/workspace/toggle/out"
LIM = json.loads(sys.argv[5])  # {"P":..,"Penf":..,"SM":..,"MEM":..}
FIGDIR = sys.argv[6]
TRIM = 0.5
n = pd.read_csv(d + "nvml.csv"); e = pd.read_csv(d + "events.csv"); ph = pd.read_csv(d + "phases.csv")
t0 = n.mono_ns.iloc[0]
for x in (n, e, ph): x["t"] = (x.mono_ns - t0) / 1e9
P = {r.phase: r.t for r in ph.itertuples()}
for c in ("power_mw", "power_inst_mw", "power_avg_mw", "energy_mj", "sm_mhz", "mem_mhz", "util_gpu", "pstate", "temp_c"):
    n[c] = pd.to_numeric(n[c], errors="coerce")
n["P"] = n.power_inst_mw.fillna(n.power_mw) / 1000
# energy-derived power at energy update points (counter resolution)
chg = n[n.energy_mj.diff().fillna(1) != 0][["t", "energy_mj"]].reset_index(drop=True)
chg["Pe"] = chg.energy_mj.diff() / chg.t.diff() / 1000
upd_inst = n.P.diff().ne(0).sum() / (n.t.iloc[-1] - n.t.iloc[0])
upd_e = len(chg) / (n.t.iloc[-1] - n.t.iloc[0])

def ev(call, site):
    return e[(e.call == call) & (e.site == site)].groupby("cycle").t.last()
on = pd.DataFrame({"en": ev("cuptiPmSamplingEnable", "enter"), "start": ev("cuptiPmSamplingStart", "exit"),
                   "stop": ev("cuptiPmSamplingStop", "enter"), "dis": ev("cuptiPmSamplingDisable", "exit")}).dropna()
on = on[on.index >= 0]
# A100: SYSCLK fallback does Enable twice in cycle 0 -> keep the last Enable before Start
en_all = e[(e.call == "cuptiPmSamplingEnable") & (e.site == "enter")]
on["en"] = [en_all[(en_all.cycle == k) & (en_all.t <= on.start[k])].t.max() for k in on.index]

def energy_mean(a, b):
    """mean power (W) from energy counter, linear interpolation at window ends"""
    if b - a < 0.3: return np.nan
    ea, eb = np.interp([a, b], chg.t, chg.energy_mj)
    return (eb - ea) / (b - a) / 1000

def wmean(col, a, b):
    s = n[(n.t >= a) & (n.t < b)][col]; return s.mean()

rows = []
ks = list(on.index)
for i, k in enumerate(ks):
    r = on.loc[k]
    off_prev = (on.dis[ks[i-1]], r.en) if i > 0 else (None, None)
    off_next = (r.dis, on.en[ks[i+1]]) if i + 1 < len(ks) else (None, None)
    if off_prev[0] is None or off_next[0] is None: continue
    W = {"on": (r.start + TRIM, r.stop - TRIM), "on_late": (r.stop - 2.5, r.stop - TRIM),
         "offp": (off_prev[0] + TRIM, off_prev[1] - TRIM), "offn": (off_next[0] + TRIM, off_next[1] - TRIM)}
    row = {"cycle": k, "t_start": r.start, "t_stop": r.stop}
    for w, (a, b) in W.items():
        row[f"E_{w}"] = energy_mean(a, b)
        for c in ("P", "sm_mhz", "mem_mhz", "util_gpu", "pstate"):
            row[f"{c}_{w}"] = wmean(c, a, b)
    rows.append(row)
C = pd.DataFrame(rows)
bs, be = P.get("bench_start", np.inf), P.get("bench_end", np.inf)
def seg(r):
    if r.t_stop + 5 < bs: return "idle_pre"
    if r.t_start - 5 > be: return "idle_post"
    if r.t_start - 5 > bs and r.t_stop + 5 < be:
        if min(r.util_gpu_on, r.util_gpu_offp, r.util_gpu_offn) >= 80: return "load"
        return "bench_other"
    return "boundary"
C["seg"] = C.apply(seg, axis=1)
C["off_E"] = (C.P_offp + C.P_offn) / 2
C["dE"] = C.P_on - C.off_E
C["dE_late"] = C.P_on_late - C.off_E
C["E_off"] = (C.E_offp + C.E_offn) / 2
C["dEn"] = C.E_on - C.E_off
for c in ("sm_mhz", "mem_mhz", "util_gpu", "pstate"):
    C[f"d_{c}"] = C[f"{c}_on"] - (C[f"{c}_offp"] + C[f"{c}_offn"]) / 2

def ci(x):
    x = np.asarray(x, float); x = x[np.isfinite(x)]
    if len(x) < 2: return (np.nan, np.nan, np.nan, len(x), np.nan)
    m = x.mean(); h = stats.t.ppf(0.975, len(x) - 1) * x.std(ddof=1) / np.sqrt(len(x))
    p = stats.ttest_1samp(x, 0).pvalue
    return m, m - h, m + h, len(x), p

# control segments
ctl = {}
ctx_end = on.en.iloc[0]
for nm, (a, b) in {"noproc_pre": (P["control_noproc_start"] + 2, P["toggler_launch"] - TRIM),
                   "ctx_only_last10s": (ctx_end - 10, ctx_end - TRIM),
                   "noproc_tail": (P["control_tail_start"] + 5, P["end"] - TRIM)}.items():
    ctl[nm] = {"P_W": round(wmean("P", a, b), 2), "E_W": round(energy_mean(a, b), 2), "SM": round(wmean("sm_mhz", a, b)), "MEM": round(wmean("mem_mhz", a, b)), "pstate": round(wmean("pstate", a, b), 2)}

# delays on idle_pre cycles, from 50 ms-resolution? use energy-derived power at update points
def delays(cs):
    out_r, out_f = [], []
    for r in cs.itertuples():
        base, top = r.off_E, r.P_on_late
        step = top - base
        if not np.isfinite(step) or step <= 0: continue
        thr = base + 0.5 * step
        s = n[(n.t > r.t_start) & (n.t < r.t_stop)]
        hit = s[s.P >= thr]
        if len(hit): out_r.append(hit.t.iloc[0] - r.t_start)
        s2 = n[(n.t > r.t_stop) & (n.t < r.t_stop + 4.5)]
        hit2 = s2[s2.P <= thr]
        if len(hit2): out_f.append(hit2.t.iloc[0] - r.t_stop)
    return out_r, out_f

Etot = energy_mean(n.t.iloc[5], n.t.iloc[-5]); Ptot = n.P.mean()
ENERGY_OK = abs(Etot / Ptot - 1) < 0.15
res = {"energy_counter_mean_W": round(Etot, 2), "power_mean_W": round(Ptot, 2), "energy_counter_consistent": bool(ENERGY_OK), "tag": tag, "gpu": gpu, "inst_update_hz": round(upd_inst, 2), "energy_update_hz": round(upd_e, 2), "controls_W": ctl,
       "trigger": e[e.call == "trigger"].site.tolist(), "n_cycles_total": int(len(on)),
       "samples_per_on": None, "segments": {}}
smp = [json.loads(l) for l in open(d + "samples.jsonl")]
res["samples_total"] = len(smp)
offb = e[(e.call == "phase") & (e.site == "off_begin")].note.str.extract(r"samples (\d+)")[0].astype(float)
res["samples_per_on"] = {"median": float(offb.median()), "min": float(offb.min()), "max": float(offb.max())}
for sname, g in C.groupby("seg"):
    m, lo, hi, k, p = ci(g.dE); ml, lol, hil, _, pl = ci(g.dE_late)
    r_, f_ = delays(g)
    res["segments"][sname] = {
        "cycles": int(k), "P_off_W": round(g.off_E.mean(), 2), "P_on_W": round(g.P_on.mean(), 2),
        "dP_W": round(m, 2), "ci95": [round(lo, 2), round(hi, 2)], "dP_pct": round(100 * m / g.off_E.mean(), 1), "p": float(f"{p:.2g}"),
        "Ectr_off_W": round(g.E_off.mean(), 2), "Ectr_dP_W": round(ci(g.dEn)[0], 2), "Ectr_ci95": [round(v, 2) for v in ci(g.dEn)[1:3]],
        "P_on_late_W": round(g.P_on_late.mean(), 2), "dP_late_W": round(ml, 2), "ci95_late": [round(lol, 2), round(hil, 2)],
        "dP_late_pct": round(100 * ml / g.off_E.mean(), 1),
        "SM_off": round(((g.sm_mhz_offp + g.sm_mhz_offn) / 2).mean()), "SM_on": round(g.sm_mhz_on.mean()), "dSM_ci": [round(v, 1) for v in ci(g.d_sm_mhz)[1:3]],
        "MEM_off": round(((g.mem_mhz_offp + g.mem_mhz_offn) / 2).mean()), "MEM_on": round(g.mem_mhz_on.mean()), "dMEM_ci": [round(v, 1) for v in ci(g.d_mem_mhz)[1:3]],
        "SM_on_late": round(g.sm_mhz_on_late.mean()), "MEM_on_late": round(g.mem_mhz_on_late.mean()), "pstate_on_late": round(g.pstate_on_late.mean(), 2),
        "power_update_interval_ms_median": round(float(np.median(np.concatenate([np.diff(n[(n.t >= a) & (n.t < b)].pipe(lambda s: s.t[s.P.diff().fillna(1) != 0]).values) for a, b in zip(g.t_start - 5, g.t_stop + 5)])) * 1e3)),
        "util_off": round(((g.util_gpu_offp + g.util_gpu_offn) / 2).mean(), 1), "util_on": round(g.util_gpu_on.mean(), 1),
        "pstate_off": round(((g.pstate_offp + g.pstate_offn) / 2).mean(), 2), "pstate_on": round(g.pstate_on.mean(), 2),
        "rise_delay_s_median": round(float(np.median(r_)), 2) if r_ else None, "fall_delay_s_median": round(float(np.median(f_)), 2) if f_ else None,
        "n_delay": [len(r_), len(f_)],
    }
C.to_csv(f"{out}/{tag}_cycles.csv", index=False)

# ---- ltrace agreement ----
lt = {}
try:
    lines = open(d + "ltrace.txt").read().splitlines()
    pat = re.compile(r"^\s*(\d+)\s+(\d\d):(\d\d):(\d\d\.\d+)\s+\S*?(cupti\w+)\(.*=\s*(-?\d+)\s*<([\d.]+)>")
    day0 = dt.datetime.fromtimestamp(e.real_ns.iloc[0] / 1e9, dt.timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    L = []
    for ln in lines:
        m = pat.match(ln)
        if m:
            sec = int(m[2]) * 3600 + int(m[3]) * 60 + float(m[4])
            L.append((m[5], day0.timestamp() + sec, float(m[7]), int(m[6])))
    L = pd.DataFrame(L, columns=["call", "real_s", "dur", "ret"])
    lt["ltrace_calls_parsed"] = len(L); lt["ltrace_lines"] = len(lines)
    ent = e[e.site == "enter"].copy(); ext = e[e.site == "exit"].copy()
    for call in ("cuptiPmSamplingEnable", "cuptiPmSamplingStart", "cuptiPmSamplingStop", "cuptiPmSamplingDisable", "cuptiPmSamplingDecodeData"):
        a = L[L.call == call].reset_index(drop=True); b = ent[ent.call == call].reset_index(drop=True)
        bx = ext[ext.call == call].reset_index(drop=True)
        k = min(len(a), len(b))
        off = (a.real_s[:k].values - b.real_ns[:k].values / 1e9) * 1e3
        durself = (bx.mono_ns[:k].values - b.mono_ns[:k].values) / 1e6
        lt[call] = {"n_ltrace": len(a), "n_self": len(b), "offset_ms_median": round(float(np.median(off)), 3),
                    "offset_ms_max_abs": round(float(np.max(np.abs(off))), 3),
                    "dur_ms_ltrace_median": round(float(np.median(a.dur[:k] * 1e3)), 3), "dur_ms_self_median": round(float(np.median(durself)), 3)}
except FileNotFoundError:
    lt["ltrace"] = "missing"
res["ltrace"] = lt

# ---- figures ----
def fig(a, b, fname, title):
    f, ax = plt.subplots(4, 1, figsize=(13, 9.5), sharex=True, gridspec_kw={"height_ratios": [3, 1.3, 1.3, 1.1]})
    s = n[(n.t >= a) & (n.t <= b)]; ce = chg[(chg.t >= a) & (chg.t <= b)]
    ax[0].plot(s.t, s.P, lw=0.7, color="tab:blue", label="NVML power (20 ms poll)")
    if ENERGY_OK: ax[0].step(ce.t, ce.Pe, where="pre", lw=1.1, color="black", alpha=0.6, label="power from energy counter")
    ax[1].plot(s.t, s.sm_mhz, lw=0.8, color="tab:orange"); ax[1].set_ylabel("SM MHz"); ax[1].set_ylim(0, LIM["SM"])
    ax[2].plot(s.t, s.mem_mhz, lw=0.8, color="tab:purple"); ax[2].set_ylabel("Mem MHz"); ax[2].set_ylim(0, LIM["MEM"])
    ax[3].plot(s.t, s.util_gpu, lw=0.8, color="tab:green"); ax[3].set_ylabel("Util %"); ax[3].set_ylim(0, 105)
    ax[0].set_ylim(0, LIM["P"])
    if LIM["Penf"] < LIM["P"]: ax[0].axhline(LIM["Penf"], color="k", ls=":", lw=0.8, label=f"enforced power limit {LIM['Penf']} W")
    ks_ = list(on.index)
    for i, k in enumerate(ks_):
        r = on.loc[k]
        if r.dis < a or r.en > b: continue
        for x in ax: x.axvspan(r.start, r.stop, color="tab:red", alpha=0.18, lw=0)
        # baseline reference: mean power of the following PM-off window (Disable .. next Enable), and of the ON window
        if i + 1 < len(ks_):
            oa, ob = r.dis + TRIM, on.en[ks_[i + 1]] - TRIM
            if ob > oa: ax[0].hlines(wmean("P", oa, ob), r.dis, on.en[ks_[i + 1]], colors="black", linestyles="--", lw=1.2)
        ax[0].hlines(wmean("P", r.start + TRIM, r.stop - TRIM), r.start, r.stop, colors="darkred", lw=1.4)
    for name, tt in P.items():
        if a <= tt <= b:
            for x in ax: x.axvline(tt, color="gray", lw=0.8, ls="--")
            ax[0].text(tt, LIM["P"] * 0.98, " " + name, fontsize=7, va="top", rotation=90, color="gray")
    ax[0].set_ylabel("Power W"); ax[0].set_title(title)
    from matplotlib.patches import Patch; from matplotlib.lines import Line2D
    h, l = ax[0].get_legend_handles_labels()
    h += [Patch(color="tab:red", alpha=0.3), Line2D([], [], color="black", ls="--"), Line2D([], [], color="darkred")]
    l += ["PM sampling ON (sampler cuptiPmSamplingStart..Stop)", "baseline: mean power of each PM-off window", "mean power of each PM-on window"]
    ax[0].legend(h, l, fontsize=7, loc="upper right", ncol=2)
    ax[3].set_xlabel("time since logger start (s, CLOCK_MONOTONIC)")
    f.tight_layout(); p = f"{FIGDIR}/{fname}"; f.savefig(p + ".png", dpi=130); f.savefig(p + ".pdf"); plt.close(f); return p

figs = [fig(n.t.min(), n.t.max(), f"{tag}_overview", f"{gpu}: CUPTI PM sampling 5 s on / 5 s off, full run (default clocks)")]
ip = C[C.seg == "idle_pre"]
if len(ip) > 4:
    a = ip.t_start.iloc[len(ip) // 2 - 2] - 3; figs.append(fig(a, a + 40, f"{tag}_idle_zoom", f"{gpu}: idle, 40 s zoom"))
ld = C[C.seg == "load"]
if len(ld) > 4:
    a = ld.t_start.iloc[len(ld) // 2 - 2] - 3; figs.append(fig(a, a + 40, f"{tag}_load_zoom", f"{gpu}: vLLM inference (alpaca b64), 40 s zoom"))
res["figures"] = figs
res["phases_s"] = {k: round(v, 1) for k, v in P.items()}
json.dump(res, open(f"{out}/{tag}_summary.json", "w"), indent=1, default=float)
print("ok", tag)
