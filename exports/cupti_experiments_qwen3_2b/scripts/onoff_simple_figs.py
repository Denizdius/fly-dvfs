"""Simple on/off figures, generation window only: one NVML power line, light shading where PM sampling is on (sampler Start exit .. Stop enter).
Generation window = TokenPowerBench batch_64_result.json energy.start_time..end_time (time.monotonic, same clock as nvml/events mono_ns); t=0 at generation start."""
import json, glob
import pandas as pd, numpy as np, matplotlib; matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Patch
D = "/workspace/toggle/data"; FIG = "/workspace/cupti_experiments_qwen3_2b/on_off_test/figures"
RUNS = {"apl18": ("apl18_20261119_020240", "RTX 5090 (apl18)", 600), "des02": ("des02_20261119_020250", "RTX 4070 Ti (des02)", 366),
        "apl11": ("apl11_20261119_020307", "A100 80GB PCIe (apl11)", 300)}
sched = {}; GEN = {}
for tag, (run, name, plim) in RUNS.items():
    d = f"{D}/{run}"
    n = pd.read_csv(f"{d}/nvml.csv"); e = pd.read_csv(f"{d}/events.csv"); t0 = n.mono_ns.iloc[0]
    n["t"] = (n.mono_ns - t0) / 1e9; e["t"] = (e.mono_ns - t0) / 1e9
    n["P"] = pd.to_numeric(n.power_inst_mw, errors="coerce").fillna(pd.to_numeric(n.power_mw, errors="coerce")) / 1000
    g = lambda c, s: e[(e.call == c) & (e.site == s)].groupby("cycle").t.last()
    on = pd.DataFrame({"start": g("cuptiPmSamplingStart", "exit"), "stop": g("cuptiPmSamplingStop", "enter")}).dropna()
    on = on[on.index >= 0]
    sched[tag] = on
    en = json.load(open(glob.glob(f"{d}/bench/*/batch_64_result.json")[0]))["energy"]
    g0, g1 = en["start_time"] - t0 / 1e9, en["end_time"] - t0 / 1e9
    GEN[tag] = (g0, g1, g1 - g0)
    def fig(a, b, fname, title, w=13):
        f, ax = plt.subplots(figsize=(w, 3.6))
        s = n[(n.t >= a) & (n.t <= b)]
        for r in on.itertuples():
            if r.stop >= a and r.start <= b: ax.axvspan(max(r.start, a) - g0, min(r.stop, b) - g0, color="tab:orange", alpha=0.22, lw=0)
        ax.plot(s.t - g0, s.P, lw=0.8, color="tab:blue")
        ax.set_xlim(a - g0, b - g0); ax.set_ylim(0, plim); ax.set_ylabel("Power (W)"); ax.set_xlabel("time since generation start (s)"); ax.set_title(title, fontsize=11, loc="left")
        ax.legend([Patch(color="tab:orange", alpha=0.35)], ["PM sampling on"], fontsize=8, loc="lower right", bbox_to_anchor=(1.0, 1.0), frameon=False, borderaxespad=0.2)
        f.tight_layout(); p = f"{FIG}/{fname}"; f.savefig(p + ".png", dpi=140); f.savefig(p + ".pdf"); plt.close(f)
    fig(g0, g1, f"{tag}_overview", f"{name}: power during generation (alpaca b64), PM sampling 5 s on / 5 s off")
    inside = on[(on.start >= g0 + 3) & (on.stop <= g1 - 3)]
    a = inside.start.iloc[max(len(inside) // 2 - 2, 0)] - 3
    fig(a, min(a + 40, g1), f"{tag}_load_zoom", f"{name}: power during generation (alpaca b64), four on/off cycles")
    print(tag, "gen window %.2f..%.2f s after logger start, %.2f s; PM-on windows inside %d; zoom %.1f..%.1f s" % (g0, g1, g1 - g0, ((on.stop > g0) & (on.start < g1)).sum(), a - g0, min(a + 40, g1) - g0))
    dur = on.stop - on.start; off = on.start.shift(-1) - on.stop
    print(tag, len(on), "on med %.2f [%.2f..%.2f]" % (dur.median(), dur.min(), dur.max()), "off med %.2f [%.2f..%.2f]" % (off.median(), off.min(), off.max()))

json.dump(GEN, open("/workspace/cupti_work/onoff_gen_window.json", "w"), indent=1)
