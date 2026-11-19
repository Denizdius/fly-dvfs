import json, glob, os, csv
import numpy as np
import matplotlib; matplotlib.use("Agg")
import matplotlib.pyplot as plt
SRC = "/workspace/cupti_work/gbx_ovh"
OUT = "/workspace/cupti_experiments_qwen3_2b/cupti_test"
GPUS = [("apl18", "NVIDIA GeForce RTX 5090 (apl18)", "RTX 5090", dict(P=600, Penf=600, SM=3105, MEM=14001)),
        ("des02", "NVIDIA GeForce RTX 4070 Ti (des02)", "RTX 4070 Ti", dict(P=366, Penf=285, SM=3150, MEM=10501)),
        ("apl11", "NVIDIA A100 80GB PCIe (apl11)", "A100 80GB", dict(P=300, Penf=300, SM=1410, MEM=1512))]
ARMS = [("baseline", "baseline", "Baseline (no CUPTI)"), ("cupti-idle", "cupti_on", "CUPTI attached, PM sampling off"),
        ("rate-250", "cupti_pm_250ms", "PM sampling 250 ms"), ("rate-500", "cupti_pm_500ms", "PM sampling 500 ms"),
        ("rate-1000", "cupti_pm_1000ms", "PM sampling 1000 ms"), ("rate-2000", "cupti_pm_2000ms", "PM sampling 2000 ms")]
SHAPES = [(ds, b) for ds in ("alpaca", "longbench") for b in (64, 128, 256)]
COL = {"baseline": "black", "cupti-idle": "tab:gray", "rate-250": "tab:red", "rate-500": "tab:orange", "rate-1000": "tab:blue", "rate-2000": "tab:green"}

def load(tag, ds, b, arm):
    d = f"{SRC}/{tag}/{ds}_b{b}_{arm}"
    fs = glob.glob(d + "/batch_*_result.json")
    if not fs: return None
    x = json.load(open(fs[0])); e = x["energy"]; cfg = json.load(open(d + "/config.json"))
    r = dict(dataset=ds, batch=b, out=cfg["output_tokens"], model=os.path.basename(cfg["model"]),
             P=e["gpu_avg_power_w"], E=e["gpu_energy_j"], tok=x["total_output_tokens"], dur=e["duration"],
             thr=x["output_tokens_per_s"], t0=e["start_time"], t1=e["end_time"], dir=d,
             nsamp=int(open(d + "/n_samples.txt").read()) if os.path.exists(d + "/n_samples.txt") else "")
    r["Jt"] = r["E"] / r["tok"]
    return r

def series(r, metric):
    f = glob.glob(f"{r['dir']}/gpu_usage_*_gpu_{metric}.json")
    if not f: return None, None
    s = json.load(open(f[0]))["samples"]
    t = np.array([q["t_s"] for q in s]) - r["t0"]; v = np.array([q["gpus"]["0"] for q in s], float)
    return t, v

data = {(g[0], ds, b, a[0]): load(g[0], ds, b, a[0]) for g in GPUS for ds, b in SHAPES for a in ARMS}
models = sorted({r["model"] for r in data.values() if r})
gaps = [k for k, v in data.items() if v is None]
pct = lambda a, b: 100 * (a / b - 1)
HDR_ABS = ["dataset", "batch", "output_tokens", "avg_power_W", "energy_J", "energy_per_token_J", "throughput_tok_s", "duration_s"]
HDR_D = ["d_power_pct", "d_energy_per_token_pct", "d_throughput_pct", "d_duration_pct", "d_energy_pct", "pm_samples_recorded", "energy_counter_J"]
tables = {}
for arm, folder, label in ARMS:
    os.makedirs(f"{OUT}/{folder}/csv", exist_ok=True); os.makedirs(f"{OUT}/{folder}/figures", exist_ok=True)
    rows_all = []
    with open(f"{OUT}/{folder}/csv/{folder}.csv", "w", newline="") as fh:
        w = csv.writer(fh)
        for gi, (tag, gname, short, lim) in enumerate(GPUS):
            if gi: w.writerow([])
            w.writerow([f"GPU: {gname}", f"arm: {label}", f"model: {', '.join(models)}", "energy = integrated NVML power (100 ms); NVML energy counter not logged in these runs"])
            w.writerow(HDR_ABS + ([] if arm == "baseline" else HDR_D))
            rows = []
            for ds, b in SHAPES:
                r = data[(tag, ds, b, arm)]; bl = data[(tag, ds, b, "baseline")]
                if r is None: w.writerow([ds, b, "MISSING"]); continue
                row = [ds, b, r["out"], round(r["P"], 2), round(r["E"], 1), round(r["Jt"], 5), round(r["thr"], 1), round(r["dur"], 2)]
                if arm != "baseline":
                    row += [round(pct(r["P"], bl["P"]), 2), round(pct(r["Jt"], bl["Jt"]), 2), round(pct(r["thr"], bl["thr"]), 2), round(pct(r["dur"], bl["dur"]), 2), round(pct(r["E"], bl["E"]), 2), r["nsamp"], "n/a"]
                w.writerow(row); rows.append(row)
            if arm != "baseline" and rows:
                m = [round(float(np.mean([x[i] for x in rows])), 2) for i in range(8, 13)]
                mrow = ["mean", "", "", "", "", "", "", ""] + m + ["", ""]
                w.writerow(mrow); rows.append(mrow)
            rows_all.append((gname, rows))
    tables[arm] = (folder, label, rows_all)

# ---- figures ----
def fig(tag, gname, short, lim, ds, b, arms, path, title):
    f, ax = plt.subplots(3, 1, figsize=(11, 7.5), sharex=True, gridspec_kw={"height_ratios": [2.2, 1, 1]})
    for arm in arms:
        r = data[(tag, ds, b, arm)]
        if r is None: continue
        lab = dict((a[0], a[2]) for a in ARMS)[arm]
        lw = 1.3 if arm == "baseline" else 0.9
        for i, m in enumerate(("power", "sm_clock", "mem_clock")):
            t, v = series(r, m)
            if t is None: continue
            ax[i].plot(t, v, color=COL[arm], lw=lw, alpha=0.9, label=f"{lab}: {r['P']:.0f} W avg, {r['Jt']*1000:.2f} mJ/tok, {r['dur']:.0f} s" if i == 0 else None)
    ax[0].set_ylim(0, lim["P"]); ax[0].set_ylabel("Power (W)")
    if lim["Penf"] < lim["P"]: ax[0].axhline(lim["Penf"], color="k", ls=":", lw=0.8, label=f"enforced power limit {lim['Penf']} W")
    ax[1].set_ylim(0, lim["SM"]); ax[1].set_ylabel("SM clock (MHz)")
    ax[2].set_ylim(0, lim["MEM"]); ax[2].set_ylabel("Mem clock (MHz)")
    ax[2].set_xlabel("time since benchmark start (s)")
    ax[0].legend(fontsize=7.5, loc="lower center"); ax[0].set_title(title, fontsize=10)
    for x in ax: x.grid(alpha=0.25)
    f.tight_layout(); f.savefig(path + ".png", dpi=130); f.savefig(path + ".pdf"); plt.close(f)

allfig = []
os.makedirs(f"{OUT}/all_arms_figures", exist_ok=True)
for tag, gname, short, lim in GPUS:
    for ds, b in SHAPES:
        cap = f"{short}, {ds} b{b}, 500 output tokens"
        p = f"{OUT}/all_arms_figures/{tag}_{ds}_b{b}_all_arms"
        fig(tag, gname, short, lim, ds, b, [a[0] for a in ARMS], p, f"{gname} -- {ds} b{b}: baseline vs all CUPTI arms ({models[0]})")
        allfig.append((p, tag, short, ds, b))
        for arm, folder, label in ARMS:
            arms = ["baseline"] if arm == "baseline" else ["baseline", arm]
            fig(tag, gname, short, lim, ds, b, arms, f"{OUT}/{folder}/figures/{tag}_{ds}_b{b}_{folder}", f"{gname} -- {ds} b{b}: {'baseline' if arm=='baseline' else 'baseline vs ' + label} ({models[0]})")
json.dump({"models": models, "gaps": [list(map(str, k)) for k in gaps], "allfig": allfig,
           "tables": {k: v for k, v in tables.items()}}, open("/workspace/cupti_work/cupti_meta.json", "w"), default=str, indent=0)
print("models", models, "gaps", gaps, "figs", len(allfig))
