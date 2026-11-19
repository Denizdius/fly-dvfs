import csv, json, os, pandas as pd
ROOT = "/workspace/cupti_experiments_qwen3_2b"
PRE = r"""\documentclass[10pt]{article}
\usepackage[a4paper,margin=1.6cm]{geometry}
\usepackage{booktabs,longtable,graphicx,float,caption,pdflscape}
\usepackage[T1]{fontenc}
\captionsetup{font=small}
\setlength{\tabcolsep}{4pt}
"""
def esc(x): return str(x).replace("_", r"\_").replace("%", r"\%").replace("&", r"\&").replace("#", r"\#")
def read_blocks(path):
    blocks, cur = [], None
    for row in csv.reader(open(path)):
        if not row: cur = None; continue
        if cur is None: cur = {"meta": row, "hdr": None, "rows": []}; blocks.append(cur)
        elif cur["hdr"] is None: cur["hdr"] = row
        else: cur["rows"].append(row)
    return blocks
def table(hdr, rows, cols, rename, caption, label, size=r"\footnotesize", fit=False):
    idx = [hdr.index(c) for c in cols]
    s = [r"\begin{table}[H]\centering" + size, r"\caption{" + caption + "}\\label{" + label + "}",
         (r"\resizebox{\textwidth}{!}{" if fit else "") + r"\begin{tabular}{" + "l" * 2 + "r" * (len(cols) - 2) + "}", r"\toprule",
         " & ".join(rename.get(c, esc(c)) for c in cols) + r" \\", r"\midrule"]
    for r in rows:
        if r and r[0] == "mean": s.append(r"\midrule")
        s.append(" & ".join(esc(r[i]) if i < len(r) else "" for i in idx) + r" \\")
    s += [r"\bottomrule", r"\end{tabular}" + ("}" if fit else ""), r"\end{table}"]
    return "\n".join(s)
REN = {"dataset": "dataset", "batch": "batch", "output_tokens": "out tok", "avg_power_W": "P (W)", "energy_J": "E (J)", "energy_per_token_J": "J/tok",
       "throughput_tok_s": "tok/s", "duration_s": "dur (s)", "d_power_pct": r"$\Delta$P \%", "d_energy_per_token_pct": r"$\Delta$J/tok \%",
       "d_throughput_pct": r"$\Delta$tok/s \%", "d_duration_pct": r"$\Delta$dur \%", "d_energy_pct": r"$\Delta$E \%", "pm_samples_recorded": "PM samples",
       "segment": "segment", "windows": "n", "SM_MHz": "SM MHz", "MEM_MHz": "Mem MHz", "d_power_ci95_lo_pct": r"CI lo \%", "d_power_ci95_hi_pct": r"CI hi \%"}
def build(path, body):
    open(path, "w").write(PRE + body + "\n\\end{document}\n")

# ---------- cupti_test tables ----------
ARMS = [("baseline", "Baseline (no CUPTI)"), ("cupti_on", "CUPTI attached, PM sampling off (cupti-idle)"), ("cupti_pm_250ms", "PM sampling every 250 ms"),
        ("cupti_pm_500ms", "PM sampling every 500 ms"), ("cupti_pm_1000ms", "PM sampling every 1000 ms"), ("cupti_pm_2000ms", "PM sampling every 2000 ms")]
CT = f"{ROOT}/cupti_test"
b = [r"\title{CUPTI overhead campaign (18 Nov 2026), Qwen3.5-2B: tables}\author{fly-dvfs / grokbot export}\date{19 Nov 2026}", r"\begin{document}\maketitle",
     r"\noindent Model Qwen3.5-2B (TokenPowerBench, vLLM 0.31, 1024 prompts, 500 output tokens, gpu-mem-util 0.85), one rep per arm, clocks unlocked, code bece6f9 + cupti-only flag. "
     r"Energy is NVML power integrated at 100 ms by the harness (primary source); the NVML total-energy counter was not logged in these runs, so no counter column is available. "
     r"$\Delta$ columns are relative to the baseline of the same GPU and shape. GPUs: RTX 5090 (apl18), RTX 4070 Ti (des02), A100 80GB PCIe (apl11).", ""]
for folder, lab in ARMS:
    b.append(r"\section*{" + esc(lab) + "}")
    for blk in read_blocks(f"{CT}/{folder}/{folder}.csv"):
        gpu = blk["meta"][0].replace("GPU: ", "")
        cols = ["dataset", "batch", "avg_power_W", "energy_J", "energy_per_token_J", "throughput_tok_s", "duration_s"]
        if folder != "baseline": cols += ["d_power_pct", "d_energy_per_token_pct", "d_throughput_pct", "d_duration_pct", "d_energy_pct", "pm_samples_recorded"]
        b.append(table(blk["hdr"], blk["rows"], cols, REN, esc(f"{lab} -- {gpu}"), f"tab:{folder}:{gpu[:12]}"))
os.makedirs(f"{CT}/tex", exist_ok=True)
build(f"{CT}/tex/cupti_test_tables.tex", "\n".join(b))

# ---------- cupti_test figures ----------
meta = json.load(open("cupti_meta.json"))
SH = {"apl18": "RTX 5090 (apl18)", "des02": "RTX 4070 Ti (des02)", "apl11": "A100 80GB PCIe (apl11)"}
LIM = {"apl18": "600 W, SM 3105 MHz, mem 14001 MHz", "des02": "366 W (max; dotted line = enforced 285 W), SM 3150 MHz, mem 10501 MHz", "apl11": "300 W, SM 1410 MHz, mem 1512 MHz"}
f = [r"\title{CUPTI overhead campaign (18 Nov 2026), Qwen3.5-2B: power and clock timelines}\author{fly-dvfs / grokbot export}\date{19 Nov 2026}",
     r"\graphicspath{{../all_arms_figures/}}", r"\begin{document}\maketitle",
     r"\noindent One figure per GPU and shape. Each overlays the baseline (black) with CUPTI attached / PM off (grey) and PM sampling at 250, 500, 1000 and 2000 ms. "
     r"Top: NVML power (harness, 100 ms); middle: SM clock; bottom: memory clock; x = seconds since the benchmark's generate start. Y-axes run from 0 to the card limits. "
     r"Legends give each arm's average power, mJ/token and duration. Per-arm figures (baseline vs one arm) are in each arm folder.", ""]
for tag in ("apl18", "des02", "apl11"):
    f.append(r"\section*{" + SH[tag] + "}")
    for p, t, short, ds, bb in [x for x in meta["allfig"] if x[1] == tag]:
        f += [r"\begin{figure}[H]\centering", r"\includegraphics[width=\textwidth]{" + os.path.basename(p) + ".pdf}",
              r"\caption{" + esc(f"{SH[tag]}, {ds}, batch {bb}, 500 output tokens: baseline vs all CUPTI arms. Y-limits = card limits ({LIM[tag]}).") + "}", r"\end{figure}", r"\clearpage" if False else ""]
build(f"{CT}/tex/cupti_test_figures.tex", "\n".join(f))

# ---------- on_off_test ----------
OT = f"{ROOT}/on_off_test"; os.makedirs(f"{OT}/tex", exist_ok=True)
tg = json.load(open("tgl_meta.json"))
o = [r"\title{CUPTI PM sampling 5\,s on / 5\,s off test (19 Nov 2026), Qwen3.5-2B}\author{fly-dvfs / grokbot export}\date{19 Nov 2026}",
     r"\graphicspath{{../figures/}}", r"\begin{document}\maketitle",
     r"\noindent One run per GPU at default clocks (no locking): about 2 min idle, then vLLM inference (alpaca, batch 64, 2048 prompts, 500 output tokens), then idle, while PM sampling was enabled for 5\,s and disabled for 5\,s throughout. "
     r"Window edges are the sampler's own cuptiPmSamplingStart/Stop timestamps (CLOCK\_MONOTONIC; cross-checked with ltrace). "
     r"\textbf{Baseline:} the toggle test has no separate no-sampling run, so window rows use the PM-off windows of the same run as the baseline (per-cycle paired difference against the mean of the two adjacent off windows, 0.5\,s trimmed at each edge). "
     r"Per-token metrics cannot be measured per 5\,s window; the whole-run row compares with the 18 Nov no-CUPTI baseline (alpaca b64, 1024 prompts), so only power, J/token and throughput are comparable there. "
     r"Power is NVML power polled at 20\,ms (primary). The NVML total-energy counter is inconsistent on both GeForce cards in this test and is not used for them.", ""]
o.append(r"\section{Main tables}")
for fn, lab in (("baseline.csv", "Baseline: PM sampling off"), ("on_off_test.csv", "PM sampling 5 s on / 5 s off")):
    for blk in read_blocks(f"{OT}/{fn}"):
        gpu = blk["meta"][0].replace("GPU: ", "")
        cols = ["segment", "windows", "avg_power_W", "energy_J", "energy_per_token_J", "throughput_tok_s", "duration_s"]
        if fn != "baseline.csv": cols += ["d_power_pct", "d_power_ci95_lo_pct", "d_power_ci95_hi_pct", "d_energy_per_token_pct", "d_throughput_pct"]
        cols += ["SM_MHz", "MEM_MHz"]
        rows = [r[:] for r in blk["rows"]]
        hdr = blk["hdr"]; si = hdr.index("segment")
        rows2 = []
        for r in rows:
            r = r[:]; v = r[si]
            v = ("idle (before)" if "before" in v else "inference, alpaca b64" if "vLLM" in v else "idle (after)" if "after" in v else "whole run, 5 s on/off" if "5 s on" in v else "whole run, no CUPTI (18 Nov)" if "no CUPTI" in v else v)
            r[si] = v + (" [PM off]" if "PM-off" in r[si] else " [PM on]" if "PM-on" in r[si] else ""); rows2.append(r)
        o.append(table(hdr, rows2, cols, REN, esc(f"{lab} -- {gpu}"), f"tab:{fn}:{gpu[:12]}", size=r"\scriptsize", fit=True))
o.append(r"\section{Power step with 95\% CI (all segments)}")
hdr = ["segment", "cycles", "P off W", "P on W", r"$\Delta$P W", "CI lo", "CI hi", r"$\Delta$P \%", "p", "SM off", "SM on", "Mem off", "Mem on", r"Ectr $\Delta$P W"]
for tag in ("apl18", "des02", "apl11"):
    s = tg[tag]
    lines = [r"\begin{table}[H]\centering\scriptsize", r"\caption{" + esc(f"{SH[tag]}: per-segment means; total cycles {s['n_cycles_total']}; trigger {', '.join(s['trigger'])}; energy counter " + ("consistent" if s["energy_counter_consistent"] else f"INCONSISTENT (counter mean {s['energy_counter_mean_W']} W vs power mean {s['power_mean_W']} W), Ectr column not usable")) + "}",
             r"\begin{tabular}{lrrrrrrrrrrrrr}\toprule", " & ".join(hdr) + r" \\\midrule"]
    for g in ("idle_pre", "load", "idle_post", "bench_other", "boundary"):
        x = s["segments"].get(g)
        if not x: continue
        lines.append(" & ".join(esc(v) for v in [g, x["cycles"], x["P_off_W"], x["P_on_W"], x["dP_W"], x["ci95"][0], x["ci95"][1], x["dP_pct"], x["p"], x["SM_off"], x["SM_on"], x["MEM_off"], x["MEM_on"], x["Ectr_dP_W"]]) + r" \\")
    lines += [r"\bottomrule\end{tabular}\end{table}"]
    o += lines
    c = s["controls_W"]
    o += [r"\begin{table}[H]\centering\scriptsize\caption{" + esc(f"{SH[tag]}: control segments (no process; CUDA context only)") + r"}\begin{tabular}{lrrrrr}\toprule control & P W & Ectr W & SM MHz & Mem MHz & pstate \\\midrule"]
    o += [" & ".join(esc(v) for v in [k, v["P_W"], v["E_W"], v["SM"], v["MEM"], v["pstate"]]) + r" \\" for k, v in c.items()]
    o += [r"\bottomrule\end{tabular}\end{table}"]
o.append(r"\section{Figures}")
TT = {"overview": "full run", "idle_zoom": "40 s zoom, idle", "load_zoom": "40 s zoom, vLLM inference"}
for tag in ("apl18", "des02", "apl11"):
    for k, v in TT.items():
        o += [r"\begin{figure}[H]\centering", r"\includegraphics[width=\textwidth]{" + f"{tag}_{k}.pdf" + "}",
              r"\caption{" + esc(f"{SH[tag]}, {v}. Red shading = every window with PM sampling on (sampler Start..Stop). Dashed black = baseline (mean power of each PM-off window); dark red = mean of each PM-on window. Panels: NVML power, SM clock, memory clock, utilisation. Y-limits = card limits ({LIM[tag]}).") + "}", r"\end{figure}"]
o.append(r"\clearpage\appendix\section{Per-cycle data}")
cols = ["cycle", "seg", "t_start", "t_stop", "P_offp", "P_on", "P_offn", "dE", "sm_mhz_on", "mem_mhz_on", "util_gpu_on"]
ren = ["cycle", "segment", "t start s", "t stop s", "P off prev", "P on", "P off next", r"$\Delta$P W", "SM on", "Mem on", "util on"]
for tag in ("apl18", "des02", "apl11"):
    C = pd.read_csv(f"tgl/{tag}_cycles.csv")
    o += [r"\subsection*{" + SH[tag] + "}", r"{\scriptsize\begin{longtable}{rlrrrrrrrrr}\toprule", " & ".join(ren) + r" \\\midrule\endhead"]
    for r in C.itertuples():
        o.append(" & ".join(esc(v) for v in [r.cycle, r.seg, f"{r.t_start:.2f}", f"{r.t_stop:.2f}", f"{r.P_offp:.2f}", f"{r.P_on:.2f}", f"{r.P_offn:.2f}", f"{r.dE:.2f}", f"{r.sm_mhz_on:.0f}", f"{r.mem_mhz_on:.0f}", f"{r.util_gpu_on:.0f}"]) + r" \\")
    o += [r"\bottomrule\end{longtable}}"]
build(f"{OT}/tex/on_off_test.tex", "\n".join(o))
print("ok")
