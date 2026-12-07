"""Load correction of decode trial scores (variant f3lc, offline study 2026-12-07: ~/flydvfs_results/analysis/load_corrected_replay.md, method c).

log(J/token) and log(s/token) of a decode window are modelled as cap effect + f(log2 running) + k * (ctx / 1e5), with f piecewise
linear (one slope per load bin 2-4, 4-8, ..., 64-128 running requests). A trial is moved to the load of the FIRST trial of its search:
    e' = e * exp(m_e(ref) - m_e(trial)),  t' = t * exp(m_t(ref) - m_t(trial))
running = mean running count over the trial's steps, ctx = mean ctx_sum (tokens) over the same steps. Zero coefficients give e' = e, t' = t.
Coefficients: lc_coef_des02_2B.json, written by snap_gs_lc/tools/fit_lc.py. For a shape listed under "loo" the leave-one-shape-out
fit is used (that shape's own runs were not in the fit); other shapes of a known family use the fit on all its shapes."""
import json
import math

KNOTS = [1, 2, 3, 4, 5, 6, 7]      # log2(running)
N_COEF = len(KNOTS)                # 6 slopes + ctx


def basis(running, ctx):
    x = math.log2(max(running, 1.0)); b = []
    for i in range(len(KNOTS) - 1):
        hi = KNOTS[i + 1] if i < len(KNOTS) - 2 else 99.0
        b.append(min(x if i == 0 else max(x, KNOTS[i]), hi) - KNOTS[i])
    return b + [ctx / 1e5]


def split_shape(shape):
    """'2B_alpaca_b128_o500' -> ('2B', 'alpaca', 'alpaca_b128_o500')"""
    model, rest = shape.split("_", 1)
    return model, rest.split("_", 1)[0], rest


class LoadCorr:
    def __init__(self, path, shape):
        d = json.load(open(path))
        model, family, key = split_shape(shape)
        if d["model"] != model:
            raise ValueError(f"load correction {path} is for model {d['model']}, not {model}")
        if key in d["loo"]:
            self.source, c = "loo:" + key, d["loo"][key]
        elif family in d["family"]:
            self.source, c = "family:" + family, d["family"][family]
        else:
            raise ValueError(f"load correction {path} has no family {family!r}")
        self.e = [float(v) for v in c["e"]]; self.t = [float(v) for v in c["t"]]
        if len(self.e) != N_COEF or len(self.t) != N_COEF or not all(map(math.isfinite, self.e + self.t)):
            raise ValueError(f"bad coefficients in {path}")

    def factors(self, running, ctx, ref):
        """(energy factor, time factor) that move a trial at (running, ctx) to ref = (running, ctx)."""
        d = [r - b for r, b in zip(basis(*ref), basis(running, ctx))]
        return (math.exp(sum(c * x for c, x in zip(self.e, d))), math.exp(sum(c * x for c, x in zip(self.t, d))))
