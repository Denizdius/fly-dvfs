import json, csv, glob, numpy as np, pandas as pd, os
R = "/workspace/cupti_experiments_qwen3_2b/on_off_test"
D = "/workspace/toggle/data"
G = [("apl18", "apl18_20261119_020240", "NVIDIA GeForce RTX 5090 (apl18)"), ("des02", "des02_20261119_020250", "NVIDIA GeForce RTX 4070 Ti (des02)"),
     ("apl11", "apl11_20261119_020307", "NVIDIA A100 80GB PCIe (apl11)")]
SEG = [("idle_pre", "idle, before inference"), ("load", "vLLM inference (alpaca b64), steady"), ("idle_post", "idle, after inference")]
H = ["dataset", "batch", "output_tokens", "segment", "windows", "avg_power_W", "energy_J", "energy_per_token_J", "throughput_tok_s", "duration_s",
     "d_power_pct", "d_energy_per_token_pct", "d_throughput_pct", "d_duration_pct", "d_power_ci95_lo_pct", "d_power_ci95_hi_pct", "SM_MHz", "MEM_MHz", "note"]
def bench(path):
    d = glob.glob(path + "/local_*")[0]; x = json.load(open(glob.glob(d + "/batch_*_result.json")[0])); e = x["energy"]; c = json.load(open(d + "/config.json"))
    return dict(P=e["gpu_avg_power_w"], E=e["gpu_energy_j"], tok=x["total_output_tokens"], dur=e["duration"], thr=x["output_tokens_per_s"], n=c["num_samples"], gmu=c.get("gpu_memory_utilization"))
pct = lambda a, b: round(100 * (a / b - 1), 2)
out_b, out_t = [], []
for tag, run, name in G:
    s = json.load(open(f"tgl/{tag}_summary.json")); C = pd.read_csv(f"tgl/{tag}_cycles.csv")
    e = pd.read_csv(f"{D}/{run}/events.csv")
    t0 = pd.read_csv(f"{D}/{run}/nvml.csv", nrows=1).mono_ns.iloc[0]; e["t"] = (e.mono_ns - t0) / 1e9
    en = e[(e.call == "cuptiPmSamplingEnable") & (e.site == "enter")].groupby("cycle").t.max()
    dis = e[(e.call == "cuptiPmSamplingDisable") & (e.site == "exit")].groupby("cycle").t.last()
    brow, trow = [], []
    for seg, lab in SEG:
        x = s["segments"].get(seg); g = C[C.seg == seg]
        if not x or not len(g): continue
        on_len = float((g.t_stop - g.t_start).mean())
        offl = [en[k + 1] - dis[k] for k in g.cycle if k in dis.index and (k + 1) in en.index]
        off_len = float(np.mean(offl))
        Pb, Pt = x["P_off_W"], x["P_on_W"]
        common = ["alpaca" if seg == "load" else "-", 64 if seg == "load" else "-", 500 if seg == "load" else "-"]
        brow.append(common + [lab + " | PM-off windows", x["cycles"], Pb, round(Pb * off_len, 1), "n/a", "n/a", round(off_len, 2), "", "", "", "", "", "",
                     x["SM_off"], x["MEM_off"], "energy_J = avg power x mean off-window length; per-token metrics not measurable per window"])
        lo, hi = x["ci95"]
        trow.append(common + [lab + " | PM-on windows (sampler Start..Stop)", x["cycles"], Pt, round(Pt * on_len, 1), "n/a", "n/a", round(on_len, 2),
                     round(100 * x["dP_W"] / Pb, 2), "n/a", "n/a", "", round(100 * lo / Pb, 2), round(100 * hi / Pb, 2), x["SM_on"], x["MEM_on"],
                     "paired per cycle vs mean of adjacent off windows; energy_J = avg power x mean on-window length"])
    tb = bench(f"{D}/{run}/bench"); ob = bench(f"/workspace/cupti_work/gbx_ovh/{tag}/alpaca_b64_baseline".replace("/alpaca_b64_baseline", "") + "/alpaca_b64_baseline") if False else None
    d = f"/workspace/cupti_work/gbx_ovh/{tag}/alpaca_b64_baseline"
    x = json.load(open(glob.glob(d + "/batch_*_result.json")[0])); ee = x["energy"]; cc = json.load(open(d + "/config.json"))
    ob = dict(P=ee["gpu_avg_power_w"], E=ee["gpu_energy_j"], tok=x["total_output_tokens"], dur=ee["duration"], thr=x["output_tokens_per_s"], n=cc["num_samples"], gmu=cc.get("gpu_memory_utilization"))
    brow.append(["alpaca", 64, 500, "whole run, no CUPTI (Nov 18 overhead-campaign baseline)", "", round(ob["P"], 2), round(ob["E"], 1), round(ob["E"] / ob["tok"], 5), round(ob["thr"], 1), round(ob["dur"], 2),
                 "", "", "", "", "", "", "", "", f"separate run: {ob['n']} prompts, gpu-mem-util {ob['gmu']}"])
    trow.append(["alpaca", 64, 500, "whole inference run, PM sampling 5 s on / 5 s off", "", round(tb["P"], 2), round(tb["E"], 1), round(tb["E"] / tb["tok"], 5), round(tb["thr"], 1), round(tb["dur"], 2),
                 pct(tb["P"], ob["P"]), pct(tb["E"] / tb["tok"], ob["E"] / ob["tok"]), pct(tb["thr"], ob["thr"]), "n/a (2x prompts)", "", "", "", "",
                 f"{tb['n']} prompts vs {ob['n']} in baseline (energy_J and duration not comparable; use J/tok, throughput, power); gpu-mem-util {tb['gmu']} vs {ob['gmu']}"])
    out_b.append((name, brow)); out_t.append((name, trow))
NOTE = ("note: the toggle test has no separate no-sampling run; window rows use the PM-off windows of the same run as baseline. "
        "Power = NVML power (20 ms poll, primary). NVML energy counter is inconsistent on the GeForce cards in this test (counter mean 80.7 vs 138.0 W on 5090, 54.0 vs 105.3 W on 4070 Ti), so it is not used; on the A100 it agrees (see tex).")
for fn, blocks, lab in (("baseline.csv", out_b, "baseline (PM sampling off)"), ("on_off_test.csv", out_t, "PM sampling 5 s on / 5 s off")):
    with open(f"{R}/{fn}", "w", newline="") as fh:
        w = csv.writer(fh)
        for i, (name, rows) in enumerate(blocks):
            if i: w.writerow([])
            w.writerow([f"GPU: {name}", f"arm: {lab}", "model: Qwen3.5-2B", NOTE])
            w.writerow(H[:10] + ([] if fn == "baseline.csv" else H[10:16]) + H[16:])
            for r in rows: w.writerow(r[:10] + ([] if fn == "baseline.csv" else r[10:16]) + r[16:])
json.dump({"b": out_b, "t": out_t, "note": NOTE}, open("tgl_tables.json", "w"), default=str)
print(open(f"{R}/on_off_test.csv").read())
