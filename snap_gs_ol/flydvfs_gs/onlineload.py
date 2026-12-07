"""f3ol: online load correction. Uses only the decode trials of the current search, nothing from earlier runs.

Joint fit over the trials measured so far, separately for log(energy/token) and log(time/token), relative to the first trial:
    y = a0 + a1 u + a2 u^2 + b (log running - log running_0) + c (ctx - ctx_0) / ctx_max,    u = (gear - gear_0) / radius
(b, c) is the effect of the load, the polynomial the effect of the clock. Weak priors centred on 0 keep the fit defined with few trials.
Every trial is then moved to the load of the first trial: value x exp(-b dlog(running) - c dctx). Fewer than MIN_TRIALS trials: factor 1."""
from __future__ import annotations
import math
import numpy as np

NOISE = 0.02                        # assumed noise of one trial (log units); 0.01 .. 0.1 gave the same result offline
PRIOR_SD = (100.0, 0.5, 0.3, 1.0, 0.5)   # a0, a1, a2, b, c
MIN_TRIALS = 3


def factors(trials, radius, load_scale=1.0):
    """trials: list of (gear, j_per_tok, s_per_tok, running_mean, ctx_mean), first = reference load. Returns [(factor_e, factor_t)].
    load_scale scales the load priors; 0 = no correction (exactly f3)."""
    n = len(trials)
    if n < MIN_TRIALS or load_scale <= 0 or any(min(x[1], x[2]) <= 0 for x in trials):
        return [(1.0, 1.0)] * n
    g0, e0, t0, r0, c0 = trials[0]
    cmax = max(x[4] for x in trials) or 1.0
    lr = lambda r: math.log(max(r, 1.0))
    X = np.array([[1.0, (g - g0) / radius, ((g - g0) / radius) ** 2, lr(r) - lr(r0), (c - c0) / cmax] for g, e, t, r, c in trials])
    sd = np.array(PRIOR_SD) * np.array([1, 1, 1, load_scale, load_scale])
    A = X.T @ X / NOISE ** 2 + np.diag(1 / sd ** 2)
    out = []
    for k, ref in ((1, e0), (2, t0)):
        y = np.array([math.log(x[k] / ref) for x in trials])
        b = np.linalg.solve(A, X.T @ y / NOISE ** 2)
        out.append(np.exp(-(X[:, 3:] @ b[3:])))
    if not np.all(np.isfinite(out)):
        return [(1.0, 1.0)] * n
    return [(float(a), float(b)) for a, b in zip(*out)]
