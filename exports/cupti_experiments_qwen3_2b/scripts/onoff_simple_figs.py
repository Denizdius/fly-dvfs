"""Simple on/off figures: one NVML power line, light shading where PM sampling is on (sampler Start exit .. Stop enter)."""
import pandas as pd, numpy as np, matplotlib; matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Patch
D = "/workspace/toggle/data"; FIG = "/workspace/cupti_experiments_qwen3_2b/on_off_test/figures"
RUNS = {"apl18": ("apl18_20261119_020240", "RTX 5090 (apl18)", 600), "des02": ("des02_20261119_020250", "RTX 4070 Ti (des02)", 366),
        "apl11": ("apl11_20261119_020307", "A100 80GB PCIe (apl11)", 300)}
sched = {}
for tag, (run, name, plim) in RUNS.items():
    d = f"{D}/{run}"
    n = pd.read_csv(f"{d}/nvml.csv"); e = pd.read_csv(f"{d}/events.csv"); t0 = n.mono_ns.iloc[0]
    n["t"] = (n.mono_ns - t0) / 1e9; e["t"] = (e.mono_ns - t0) / 1e9
    n["P"] = pd.to_numeric(n.power_inst_mw, errors="coerce").fillna(pd.to_numeric(n.power_mw, errors="coerce")) / 1000
    g = lambda c, s: e[(e.call == c) & (e.site == s)].groupby("cycle").t.last()
    on = pd.DataFrame({"start": g("cuptiPmSamplingStart", "exit"), "stop": g("cuptiPmSamplingStop", "enter")}).dropna()
    on = on[on.index >= 0]
    sched[tag] = on
    C = pd.read_csv(f"/workspace/toggle/out/{tag}_cycles.csv")
    def fig(a, b, fname, title, w=13):
        f, ax = plt.subplots(figsize=(w, 3.6))
        s = n[(n.t >= a) & (n.t <= b)]
        for r in on.itertuples():
            if r.stop >= a and r.start <= b: ax.axvspan(max(r.start, a), min(r.stop, b), color="tab:orange", alpha=0.22, lw=0)
        ax.plot(s.t, s.P, lw=0.8, color="tab:blue")
        ax.set_xlim(a, b); ax.set_ylim(0, plim); ax.set_ylabel("Power (W)"); ax.set_xlabel("time (s)"); ax.set_title(title, fontsize=11, loc="left")
        ax.legend([Patch(color="tab:orange", alpha=0.35)], ["PM sampling on"], fontsize=8, loc="lower right", bbox_to_anchor=(1.0, 1.0), frameon=False, borderaxespad=0.2)
        f.tight_layout(); p = f"{FIG}/{fname}"; f.savefig(p + ".png", dpi=140); f.savefig(p + ".pdf"); plt.close(f)
    fig(n.t.min(), n.t.max(), f"{tag}_overview", f"{name}: power, PM sampling 5 s on / 5 s off")
    for seg, lab in (("idle_pre", "idle"), ("load", "vLLM inference, alpaca b64")):
        x = C[C.seg == seg]
        a = x.t_start.iloc[len(x) // 2 - 2] - 3
        fig(a, a + 40, f"{tag}_{seg.split('_')[0]}_zoom", f"{name}: power during {lab}, PM sampling 5 s on / 5 s off")
    dur = on.stop - on.start; off = on.start.shift(-1) - on.stop
    print(tag, len(on), "on med %.2f [%.2f..%.2f]" % (dur.median(), dur.min(), dur.max()), "off med %.2f [%.2f..%.2f]" % (off.median(), off.min(), off.max()))
