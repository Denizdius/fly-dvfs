"""One figure per GPU: NVML power over time, native vs cupti_pm, t = 0 at workload start.
usage: python3 plot_power.py RESULTS_DIR OUT_DIR"""
import csv, os, re, sys
import numpy as np, matplotlib; matplotlib.use("Agg"); import matplotlib.pyplot as plt
R, O = sys.argv[1], sys.argv[2]
GPUS = {"apl18_rtx5090": ("RTX 5090", 600), "des02_rtx4070ti": ("RTX 4070 Ti", 285)}
for g, (name, ymax) in GPUS.items():
    fig, ax = plt.subplots(figsize=(7, 3.2)); ok = False; tend = 0
    for arm, c in (("native", "tab:blue"), ("cupti_pm", "tab:red")):
        d = os.path.join(R, arm, g)
        if not os.path.exists(os.path.join(d, "nvml.csv")): continue
        rows = list(csv.DictReader(open(os.path.join(d, "nvml.csv"))))
        t0 = int(re.search(r"^MARK workload_start (\d+)", open(os.path.join(d, "run.log")).read(), re.M).group(1))
        t1 = int(re.search(r"^MARK workload_end (\d+)", open(os.path.join(d, "run.log")).read(), re.M).group(1))
        t = np.array([(int(r["mono_ns"]) - t0) / 1e9 for r in rows]); tend = max(tend, (t1 - t0) / 1e9)
        p = np.array([float(r["power_inst_mw"]) if float(r["power_inst_mw"]) > 0 else float(r["power_mw"]) for r in rows]) / 1000
        ax.plot(t, p, color=c, lw=0.9, label=arm); ok = True
    if not ok: plt.close(fig); continue
    ax.set_ylim(0, ymax); ax.set_xlim(0, tend); ax.set_xlabel("time since workload start (s)"); ax.set_ylabel("power (W)")
    ax.set_title(f"vector add 100k, {name}"); ax.legend(frameon=False, loc="upper right")
    fig.tight_layout()
    for ext in ("png", "pdf"): fig.savefig(os.path.join(O, f"power_{g}.{ext}"), dpi=150)
    plt.close(fig)
