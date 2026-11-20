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
b = [r"\title{CUPTI test, Qwen3.5-2B: tables}\author{}\date{18 Nov 2026}", r"\begin{document}\maketitle", ""]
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
f = [r"\title{CUPTI test, Qwen3.5-2B: figures}\author{}\date{18 Nov 2026}",
     r"\graphicspath{{../all_arms_figures/}}", r"\begin{document}\maketitle", ""]
for tag in ("apl18", "des02", "apl11"):
    f.append(r"\section*{" + SH[tag] + "}")
    for p, t, short, ds, bb in [x for x in meta["allfig"] if x[1] == tag]:
        f += [r"\begin{figure}[H]\centering", r"\includegraphics[width=\textwidth]{" + os.path.basename(p) + ".pdf}",
              r"\caption{" + esc(f"Baseline vs CUPTI on (PM off), PM 250/500/1000/2000 ms: {ds}, batch {bb}, {SH[tag]}") + "}", r"\end{figure}", r"\clearpage" if False else ""]
build(f"{CT}/tex/cupti_test_figures.tex", "\n".join(f))

# on_off_test tex is built by build_onoff_tex.py
print("ok")
