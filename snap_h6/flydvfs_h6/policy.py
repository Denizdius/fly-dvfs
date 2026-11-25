"""h6 decision policy: best-level EDP memory and back-off.

The A/B sampler, dead-time handling, and clock lock live in __main__.py (same
as h5). This module is GPU-free and unit-tested: after each accepted pair it
says whether to step, back off to the best level, or hold.

Rules (Deniz t229u):
- Keep the 0.025 grid step (same as h5). One step per decision. A larger step
  would skip levels we have just shown matter (A100 best static is 75%, and
  mid-grid levels such as 0.80 vs 0.825 were distinguishable).
- Store per-level EDP-ratio estimates (time ratio x energy ratio vs 100%)
  separately for prefill and decode. A level is trusted only after >= 2 A/B
  pairs. Pairs can be restricted to a matched running-count / context window,
  otherwise they are already normalised as ratios vs a contemporaneous 100%
  block.
- Step (usually down) only while the measured EDP at the current level
  strictly improves on every other trusted level. The fitted optimum is
  advisory: it proposes the direction or whether to take that next step, and
  never forces a move past a measured worse level.
- If the current level is worse than the best by more than about 1%, or a
  noise-aware margin if the pairs are noisier, back off to the best level and
  hold.
- If it is not better (flat or slightly worse within the margin), hold the
  best level; do not keep walking.
- While holding, the controller periodically re-probes one step lower and
  then one step higher to track regime changes (see next_probe()).
"""
from __future__ import annotations

STEP = 0.025
FLOOR = 0.50
PRIOR = 0.90
MARGIN = 0.01
MIN_PAIRS = 2
MATCH = 0.15
MAX_HOLD = round(1.0 - STEP, 4)  # 0.975, same as h5


def _r(x):
    return round(float(x), 4)


def edp_ratio(rt, re):
    return float(rt) * float(re)


def mean_edp(pairs):
    if not pairs:
        return None
    return sum(edp_ratio(p[0], p[1]) for p in pairs) / len(pairs)


def matched(pairs, run=None, ctx=None, match=MATCH):
    if not pairs:
        return []
    if run is None and ctx is None:
        return list(pairs)
    out = []
    for p in pairs:
        r = p[2] if len(p) > 2 else None
        c = p[3] if len(p) > 3 else None
        if run is not None and r is not None and abs(r - run) > match * max(run, 1):
            continue
        if ctx is not None and c is not None and abs(c - ctx) > match * max(ctx, 1):
            continue
        out.append(p)
    return out


def _pairs_for_level(data, level, run=None, ctx=None, match=MATCH, min_pairs=MIN_PAIRS):
    """Return the pairs used to score `level`, or [] if it is not yet trusted.

    Prefer a matched running-count / context window when it already has
    min_pairs samples. Otherwise fall back to every pair at that level: each
    pair is already a ratio vs a contemporaneous 100% block, so it is
    normalised even when the load has drifted (Deniz: "matched ... or
    normalised"). Requiring a 15% match *across* pairs was too strict on the
    5090, where the running count naturally drops as the batch drains and two
    good pairs at 0.90 were never combined.
    """
    v = list(data.get(_r(level), []) or [])
    if run is None and ctx is None:
        return v if len(v) >= min_pairs else []
    m = matched(v, run, ctx, match)
    if len(m) >= min_pairs:
        return m
    return v if len(v) >= min_pairs else []


def trusted_edp(data, level, run=None, ctx=None, match=MATCH, min_pairs=MIN_PAIRS):
    src = _pairs_for_level(data, level, run, ctx, match, min_pairs)
    if len(src) < min_pairs:
        return None, src
    return mean_edp(src), src


def _se_edp(pairs):
    if not pairs or len(pairs) < 2:
        return 0.0
    xs = [edp_ratio(p[0], p[1]) for p in pairs]
    mu = sum(xs) / len(xs)
    var = sum((x - mu) ** 2 for x in xs) / (len(xs) - 1)
    return 1.96 * (var ** 0.5) / (len(xs) ** 0.5)


def noise_margin(pairs_a, pairs_b, floor=MARGIN):
    """Absolute margin on the EDP ratio; at least `floor` (default 1%)."""
    return max(float(floor), _se_edp(pairs_a) + _se_edp(pairs_b))


def best_of(data, run=None, ctx=None, match=MATCH, min_pairs=MIN_PAIRS):
    best = None  # (edp, level, pairs)
    for f in data:
        edp, src = trusted_edp(data, f, run, ctx, match, min_pairs)
        if edp is None:
            continue
        if best is None or edp < best[0] - 1e-15:
            best = (edp, _r(f), src)
    return best


def clip_hold(x, floor=FLOOR, step=STEP):
    return max(floor, min(MAX_HOLD, _r(x)))


def step_toward(src, dest, floor=FLOOR, step=STEP):
    src = _r(src)
    dest = _r(dest)
    if dest > src + 1e-9:
        return clip_hold(src + step, floor, step)
    if dest < src - 1e-9:
        return clip_hold(src - step, floor, step)
    return src


def counted_pairs(data, hold, run=None, ctx=None, match=MATCH, min_pairs=MIN_PAIRS):
    v = list(data.get(_r(hold), []) or [])
    if run is None and ctx is None:
        return len(v)
    m = matched(v, run, ctx, match)
    return len(m) if len(m) >= min_pairs else len(v)


def next_probe(best, floor=FLOOR, step=STEP, last_probe_dir=None, allow_up=True):
    """Alternate a one-step probe below the best level, then one above."""
    best = _r(best)
    down = _r(best - step)
    up = _r(best + step)
    want_down = last_probe_dir != "down" and down >= floor - 1e-9
    want_up = allow_up and last_probe_dir != "up" and up <= MAX_HOLD + 1e-9
    # Prefer the direction we have not just tried. Default first probe is down.
    if last_probe_dir == "up" and want_down:
        return down, "down"
    if last_probe_dir == "down" and want_up:
        return up, "up"
    if want_down:
        return down, "down"
    if want_up:
        return up, "up"
    if down >= floor - 1e-9:
        return down, "down"
    if allow_up and up <= MAX_HOLD + 1e-9:
        return up, "up"
    return None, None


def decide(hold, data, fstar, floor=FLOOR, step=STEP, run=None, ctx=None,
           match=MATCH, margin_floor=MARGIN, probing=False, probe_from=None,
           min_pairs=MIN_PAIRS):
    """Decide after an accepted pair measured at `hold`.

    `data` maps level -> list of (rt, re[, run, ctx]) including the new pair.
    `fstar` is the fitted optimum (advisory); may be None.
    Returns a dict with action, hold, reason, settled, probing, probe_from,
    best, best_edp, margin, fstar.
    """
    hold = _r(hold)
    n = counted_pairs(data, hold, run, ctx, match)
    if n < min_pairs:
        return dict(action="pair", hold=hold,
                    reason=f"need {min_pairs} pairs at hold (have {n})",
                    settled=False, probing=probing, probe_from=probe_from,
                    best=None, best_edp=None, margin=None, fstar=fstar)

    edp_hold, src_hold = trusted_edp(data, hold, run, ctx, match, min_pairs)
    best = best_of(data, run, ctx, match, min_pairs)
    if edp_hold is None or best is None:
        return dict(action="pair", hold=hold, reason="level not yet trusted",
                    settled=False, probing=probing, probe_from=probe_from,
                    best=None, best_edp=None, margin=None, fstar=fstar)
    bedp, blvl, bsrc = best
    margin = noise_margin(src_hold, bsrc, margin_floor)

    def result(action, new_hold, reason, settled, probing_=False, probe_from_=None):
        return dict(action=action, hold=_r(new_hold), reason=reason,
                    settled=settled, probing=probing_, probe_from=probe_from_,
                    best=blvl, best_edp=bedp, margin=margin, fstar=fstar)

    # --- re-probe from a held best -----------------------------------------
    if probing:
        if hold == blvl and (probe_from is None or hold != _r(probe_from)):
            direction = hold - _r(probe_from) if probe_from is not None else 0.0
            if fstar is not None and abs(fstar - hold) < step - 1e-9:
                return result("settle", hold,
                              f"probe improved EDP to {edp_hold:.4f}; fit {fstar:.4f} agrees, hold",
                              True)
            if fstar is not None and direction != 0 and (fstar - hold) * direction < -1e-9:
                return result("settle", hold,
                              f"probe improved EDP to {edp_hold:.4f}; fit does not continue that way",
                              True)
            if direction != 0:
                nxt = clip_hold(hold + (step if direction > 0 else -step), floor, step)
            elif fstar is not None:
                nxt = step_toward(hold, fstar, floor, step)
            else:
                nxt = hold
            if nxt != hold:
                n_edp, _ = trusted_edp(data, nxt, run, ctx, match, min_pairs)
                if n_edp is not None and n_edp >= edp_hold - 1e-15:
                    return result("settle", hold,
                                  f"probe improved EDP to {edp_hold:.4f}; neighbor {nxt:.4f} already not better",
                                  True)
                return result("move", nxt,
                              f"probe improved EDP to {edp_hold:.4f}; continue to {nxt:.4f}",
                              False)
            return result("settle", hold,
                          f"probe improved EDP to {edp_hold:.4f}; no further step",
                          True)
        if edp_hold > bedp * (1.0 + margin) + 1e-15:
            return result("backoff", blvl,
                          f"probe EDP {edp_hold:.4f} at {hold:.4f} worse than best "
                          f"{blvl:.4f}={bedp:.4f} by more than {margin:.3f}",
                          True)
        return result("settle", blvl,
                      f"probe EDP {edp_hold:.4f} at {hold:.4f} not better than best "
                      f"{blvl:.4f}={bedp:.4f}",
                      True)

    # --- exploration -------------------------------------------------------
    if blvl != hold:
        # Not the best: never walk further. Return to the best level and hold.
        if edp_hold > bedp * (1.0 + margin) + 1e-15:
            return result("backoff", blvl,
                          f"EDP {edp_hold:.4f} at {hold:.4f} worse than best "
                          f"{blvl:.4f}={bedp:.4f} by more than {margin:.3f}",
                          True)
        return result("backoff", blvl,
                      f"EDP {edp_hold:.4f} at {hold:.4f} did not beat "
                      f"{blvl:.4f}={bedp:.4f}; hold best",
                      True)

    # Current hold is the unique best among trusted levels.
    others = []
    for f in data:
        if _r(f) == hold:
            continue
        edp, _ = trusted_edp(data, f, run, ctx, match, min_pairs)
        if edp is not None:
            others.append(edp)
    improved = (not others) or (edp_hold < min(others) - 1e-15)

    if others and not improved:
        return result("settle", hold,
                      f"EDP {edp_hold:.4f} did not improve on the previous best; hold",
                      True)

    # First trusted level, or this level improved: the fit may propose a step.
    if fstar is None:
        if not others:
            # No model yet that we want to follow blindly; still take a first
            # downward step from the prior so the memory can form. Callers
            # usually pass a fit (h5 prior is one pseudo-pair).
            fstar = hold - step
        else:
            fstar = hold
    if abs(fstar - hold) < step - 1e-9:
        return result("settle", hold,
                      f"best EDP {edp_hold:.4f}; fit {fstar:.4f} agrees, hold",
                      True)
    nxt = step_toward(hold, fstar, floor, step)
    if nxt == hold:
        return result("settle", hold,
                      f"best EDP {edp_hold:.4f}; no room to step toward fit {fstar:.4f}",
                      True)
    n_edp, _ = trusted_edp(data, nxt, run, ctx, match, min_pairs)
    if n_edp is not None and n_edp >= edp_hold - 1e-15:
        return result("settle", hold,
                      f"best EDP {edp_hold:.4f}; neighbor {nxt:.4f} already measured "
                      f"not better ({n_edp:.4f})",
                      True)
    why = (f"first step toward fit {fstar:.4f}" if not others
           else f"EDP improved to {edp_hold:.4f}; step toward fit {fstar:.4f}")
    return result("move", nxt, why, False)
