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

SH = {"apl18": "RTX 5090 (apl18)", "des02": "RTX 4070 Ti (des02)", "apl11": "A100 80GB PCIe (apl11)"}
LIM = {"apl18": "600 W, SM 3105 MHz, mem 14001 MHz", "des02": "366 W (max; dotted line = enforced 285 W), SM 3150 MHz, mem 10501 MHz", "apl11": "300 W, SM 1410 MHz, mem 1512 MHz"}
# ---------- on_off_test ----------
OT = f"{ROOT}/on_off_test"; os.makedirs(f"{OT}/tex", exist_ok=True)
tg = json.load(open("tgl_meta.json"))
o = [r"\title{PM sampling on/off test (5\,s / 5\,s), Qwen3.5-2B}\author{}\date{19 Nov 2026}",
     r"\graphicspath{{../figures/}}", r"\begin{document}\maketitle", ""]
o.append(r"\section{Tables}")
for fn, lab in (("baseline.csv", "PM off (baseline)"), ("on_off_test.csv", "PM sampling on/off (5 s / 5 s)")):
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
        o.append(table(hdr, rows2, cols, REN, esc(f"{lab}: {SH[next(k for k in SH if k in gpu)]}"), f"tab:{fn}:{gpu[:12]}", size=r"\scriptsize", fit=True))
o.append(r"\section{Power step (95\% CI)}")
hdr = ["segment", "cycles", "P off W", "P on W", r"$\Delta$P W", "CI lo", "CI hi", r"$\Delta$P \%", "p", "SM off", "SM on", "Mem off", "Mem on", r"Ectr $\Delta$P W"]
for tag in ("apl18", "des02", "apl11"):
    s = tg[tag]
    lines = [r"\begin{table}[H]\centering\scriptsize", r"\caption{" + esc(f"Power step per segment: {SH[tag]}" + ("" if s["energy_counter_consistent"] else " (Ectr invalid)")) + "}",
             r"\begin{tabular}{lrrrrrrrrrrrrr}\toprule", " & ".join(hdr) + r" \\\midrule"]
    for g in ("idle_pre", "load", "idle_post", "bench_other", "boundary"):
        x = s["segments"].get(g)
        if not x: continue
        lines.append(" & ".join(esc(v) for v in [g, x["cycles"], x["P_off_W"], x["P_on_W"], x["dP_W"], x["ci95"][0], x["ci95"][1], x["dP_pct"], x["p"], x["SM_off"], x["SM_on"], x["MEM_off"], x["MEM_on"], x["Ectr_dP_W"]]) + r" \\")
    lines += [r"\bottomrule\end{tabular}\end{table}"]
    o += lines
    c = s["controls_W"]
    o += [r"\begin{table}[H]\centering\scriptsize\caption{" + esc(f"Control segments: {SH[tag]}") + r"}\begin{tabular}{lrrrrr}\toprule control & P W & Ectr W & SM MHz & Mem MHz & pstate \\\midrule"]
    o += [" & ".join(esc(v) for v in [k, v["P_W"], v["E_W"], v["SM"], v["MEM"], v["pstate"]]) + r" \\" for k, v in c.items()]
    o += [r"\bottomrule\end{tabular}\end{table}"]
o.append(r"\section{Figures}")
TT = {"overview": "whole generation window"}
GW = json.load(open("onoff_gen_window.json"))
PL = {"apl18": "600 W", "des02": "366 W", "apl11": "300 W"}
for tag in ("apl18", "des02", "apl11"):
    for k, v in TT.items():
        o += [r"\begin{figure}[H]\centering", r"\includegraphics[width=\textwidth]{" + f"{tag}_{k}.pdf" + "}",
              r"\caption{" + esc(f"PM sampling on/off (5 s / 5 s): alpaca, batch 64, {SH[tag]}") + "}", r"\end{figure}"]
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
