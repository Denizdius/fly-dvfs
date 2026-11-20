"""Summarize cupti_vectoradd_test results: per arm/GPU summary.csv plus summary_all.csv with cupti_pm vs native deltas.
Workload window = MARK workload_start .. workload_end (CLOCK_MONOTONIC, same clock as nvml.csv mono_ns).
usage: python3 summarize.py RESULTS_DIR"""
import csv, os, re, sys
import numpy as np
R = sys.argv[1]; ARMS = ["native", "cupti_pm"]
def load(d):
    rows = list(csv.DictReader(open(os.path.join(d, "nvml.csv"))))
    a = {k: np.array([float(r[k]) for r in rows]) for k in rows[0]}
    log = open(os.path.join(d, "run.log")).read()
    marks = {m.group(1): int(m.group(2)) for m in re.finditer(r"^MARK (\S+) (\d+)", log, re.M)}
    lp = re.search(r"LOOP_GPU_MS ([\d.]+) ITER (\d+) PER_LAUNCH_US ([\d.]+)", log)
    ns = re.search(r"Total num of Samples: (\d+)", log)
    return a, marks, lp, ns, log
def summ(d):
    a, mk, lp, ns, log = load(d)
    t0, t1 = mk["workload_start"], mk["workload_end"]
    t = a["mono_ns"]; w = (t >= t0) & (t <= t1)
    p = np.where(a["power_inst_mw"] > 0, a["power_inst_mw"], a["power_mw"]) / 1000.0
    tw = np.concatenate([[t0], t[w], [t1]]); pw = np.interp(tw, t, p)
    e_trap = getattr(np, "trapezoid", getattr(np, "trapz", None))(pw, tw / 1e9)
    e_ctr = (np.interp(t1, t, a["energy_mj"]) - np.interp(t0, t, a["energy_mj"])) / 1000.0
    dur = (t1 - t0) / 1e9
    idle = (t < t0 - 2e9)
    out = dict(duration_s=round(dur, 3), avg_power_w=round(e_trap / dur, 2), avg_power_nvml_usage_w=round(a["power_mw"][w].mean() / 1000, 2),
               energy_j=round(e_trap, 1), energy_counter_j=round(e_ctr, 1),
               avg_sm_mhz=round(a["sm_mhz"][w].mean(), 1), avg_mem_mhz=round(a["mem_mhz"][w].mean(), 1),
               max_mem_used_mib=round(a["mem_used_mib"].max(), 1), avg_util_gpu=round(a["util_gpu"][w].mean(), 1),
               idle_power_before_w=round(p[idle].mean(), 2), nvml_samples_in_window=int(w.sum()),
               kernel_loop_gpu_ms=float(lp.group(1)) if lp else "", kernel_time_per_launch_us=float(lp.group(3)) if lp else "",
               iterations=int(lp.group(2)) if lp else "", verification="passed" if "Result verification passed" in log else "FAILED",
               pm_samples=int(ns.group(1)) if ns else "",
               pm_stop_to_print_done_s=round((mk["print_done"] - mk["pm_stop"]) / 1e9, 3) if "print_done" in mk else "")
    return out
gpus = sorted({g for arm in ARMS if os.path.isdir(os.path.join(R, arm)) for g in os.listdir(os.path.join(R, arm))})
allrows = []
for g in gpus:
    S = {}
    for arm in ARMS:
        d = os.path.join(R, arm, g)
        if not os.path.exists(os.path.join(d, "run.log")): continue
        S[arm] = summ(d)
        with open(os.path.join(d, "summary.csv"), "w", newline="") as f:
            wr = csv.DictWriter(f, fieldnames=["arm", "gpu"] + list(S[arm])); wr.writeheader(); wr.writerow(dict(arm=arm, gpu=g, **S[arm]))
        allrows.append(dict(arm=arm, gpu=g, **S[arm]))
    if len(S) == 2:
        dl = {}
        for k, v in S["native"].items():
            c = S["cupti_pm"][k]
            if isinstance(v, (int, float)) and isinstance(c, (int, float)) and not isinstance(v, bool):
                dl[k] = round(c - v, 3)
        allrows.append(dict(arm="delta_cupti_pm_minus_native", gpu=g, **dl))
        allrows.append(dict(arm="delta_pct", gpu=g, **{k: round(100 * (S["cupti_pm"][k] - v) / v, 2) for k, v in S["native"].items()
                                                         if isinstance(v, (int, float)) and isinstance(S["cupti_pm"][k], (int, float)) and v}))
keys = ["arm", "gpu"] + [k for k in allrows[0] if k not in ("arm", "gpu")]
with open(os.path.join(R, "summary_all.csv"), "w", newline="") as f:
    wr = csv.DictWriter(f, fieldnames=keys, restval=""); wr.writeheader(); [wr.writerow(r) for r in allrows]
for r in allrows: print(r)
