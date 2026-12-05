"""ANALYSIS ONLY: can the best static cap be predicted before a run? (Deniz, 2026-12-05)
1) Roofline for Qwen3.5-2B decode (weights 3.76 GB/step, linear-attention state 37.7 MB/seq/step assumed fp32, KV 12.3 KB/token
   on the 6 full-attention layers) vs the measured uncapped step time of the alpaca shapes (decode-dominated).
2) EDP loss vs the per-shape best static cap for three predictors: a per-GPU constant (leave-one-out median of the other
   shapes' best caps), holding the f3 start (0.90 x sustained), and the roofline knee (always below the 60 % floor here).
GPU specs are spec-sheet approximations (dense BF16 tensor FLOP/s with FP32 accumulate, memory bandwidth)."""
import sys, statistics as st
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1])); sys.path.insert(0, str(Path(__file__).resolve().parent))
from sim_static import load, CAPS, interp
SUST = {"4070Ti": 0.91, "RTXPRO6000": 0.99, "A100": 1.0, "5090": 1.0}
d = load()
for gpu in SUST:
    ks = sorted(x for x in d if x[0] == gpu); res = {"loo": [], "f3": [], "roof": []}; errs = []
    for k in ks:
        s = d[k]; E = lambda p: interp(s["tr"], p) * interp(s["er"], p); best = min(E(c) for c in CAPS)
        bc = min(CAPS, key=lambda c: s["tr"][c] * s["er"][c])
        p = st.median(min(CAPS, key=lambda c: d[o]["tr"][c] * d[o]["er"][c]) for o in ks if o != k)
        res["loo"].append(100 * (E(p) - best)); errs.append(abs(p - bc))
        res["f3"].append(100 * (E(90 * SUST[gpu]) - best)); res["roof"].append(100 * (E(60) - best))
    print(f"{gpu:11s} per-GPU constant: EDP loss {st.mean(res['loo']):.1f} pp (worst {max(res['loo']):.1f}), cap error {st.mean(errs):.1f} pts | "
          f"f3 start held: {st.mean(res['f3']):.1f} pp | roofline knee (60 %): {st.mean(res['roof']):.1f} pp")
