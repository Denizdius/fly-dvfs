#!/usr/bin/env python3
"""GPU-free tests for the h6 memory / back-off policy.

The walk-down case is the A100 alpaca b8 failure mode: the h5 fit kept
stepping toward 0.675 after 0.80 already had the best measured EDP.
"""
from flydvfs_h6.policy import decide, next_probe, counted_pairs, STEP, MARGIN


def pairs(edp, n=2, rt=None, run=10.0, ctx=1000.0):
    """Build n identical (rt, re, run, ctx) pairs with the given EDP ratio.

    Time ratio is slightly above 1; energy ratio is set so rt*re = edp.
    """
    if rt is None:
        rt = 1.05 if edp >= 1 else 1.0 + max(0.0, (1.0 - edp) * 0.4)
    re = edp / rt
    return [(rt, re, run, ctx) for _ in range(n)]


def walk(levels_edp, fstar, start=0.90):
    """Replay a downhill walk. levels_edp: {level: edp_ratio}."""
    data = {}
    hold = start
    probing = False
    probe_from = None
    log = []
    # safety bound
    for _ in range(40):
        data.setdefault(round(hold, 4), [])
        if counted_pairs(data, hold) < 2:
            data[round(hold, 4)] = pairs(levels_edp[round(hold, 4)])
        d = decide(hold, data, fstar, probing=probing, probe_from=probe_from)
        log.append((round(hold, 4), d["action"], d["hold"], d["settled"], d.get("best")))
        probing, probe_from = d["probing"], d["probe_from"]
        if d["action"] in ("settle", "backoff") and d["settled"]:
            hold = d["hold"]
            break
        hold = d["hold"]
    return log, hold


def test_needs_two_pairs():
    data = {0.9: pairs(0.85, n=1)}
    d = decide(0.90, data, fstar=0.70)
    assert d["action"] == "pair" and d["hold"] == 0.90 and not d["settled"]


def test_first_step_toward_fit():
    data = {0.9: pairs(0.88, n=2)}
    d = decide(0.90, data, fstar=0.70)
    assert d["action"] == "move" and d["hold"] == 0.875 and not d["settled"]


def test_fit_agrees_settle():
    data = {0.9: pairs(0.88, n=2)}
    d = decide(0.90, data, fstar=0.90)
    assert d["action"] == "settle" and d["hold"] == 0.90 and d["settled"]


def test_improves_then_backoff_not_overshoot():
    # Typical A100-style bowl: best at 0.80, worse below.
    edp = {
        0.90: 0.820, 0.875: 0.800, 0.85: 0.780, 0.825: 0.760,
        0.80: 0.745, 0.775: 0.770, 0.75: 0.800, 0.725: 0.830,
        0.70: 0.860, 0.675: 0.890, 0.65: 0.920,
    }
    log, hold = walk(edp, fstar=0.65)
    actions = [a for _, a, _, _, _ in log]
    holds_visited = [h for h, *_ in log]
    assert "backoff" in actions
    assert hold == 0.80
    assert 0.675 not in holds_visited
    assert 0.70 not in holds_visited
    # last decision is backoff from 0.775 to 0.80
    assert log[-1][1] == "backoff" and log[-1][2] == 0.80
    assert 0.80 in holds_visited and 0.775 in holds_visited


def test_within_margin_holds_best():
    # 0.875 is 0.5% worse than 0.90: not an improvement, back to 0.90.
    data = {0.90: pairs(0.800, n=2), 0.875: pairs(0.804, n=2)}
    d = decide(0.875, data, fstar=0.70)
    assert d["action"] == "backoff" and d["hold"] == 0.90 and d["settled"]
    assert d["margin"] >= MARGIN - 1e-12


def test_worse_than_margin_backoffs():
    data = {0.90: pairs(0.800, n=2), 0.875: pairs(0.830, n=2)}  # 3.75% worse
    d = decide(0.875, data, fstar=0.70)
    assert d["action"] == "backoff" and d["hold"] == 0.90 and d["settled"]
    assert "worse than best" in d["reason"]


def test_noise_aware_margin():
    # Wide spread at the new level -> margin > 1%, but we still hold the best
    # rather than walking down.
    noisy = [(1.0, 0.70, 10, 1000), (1.2, 1.00, 10, 1000)]  # EDP 0.70 and 1.20, mean 0.95
    data = {0.90: pairs(0.80, n=2), 0.875: noisy}
    d = decide(0.875, data, fstar=0.70)
    assert d["hold"] == 0.90 and d["settled"]
    assert d["margin"] > MARGIN


def test_matched_context_prefers_window_else_normalises():
    # One pair is not enough, even if older pairs exist? No: two older pairs
    # plus a new one are already enough via the normalised fallback. A single
    # pair alone is not.
    data = {0.90: pairs(0.88, n=1, run=10, ctx=5000)}
    d = decide(0.90, data, fstar=0.70, run=10, ctx=5000)
    assert d["action"] == "pair" and "need 2 pairs" in d["reason"]
    # Two pairs whose running counts differ by ~18% (as on the 5090 alpaca b8
    # first real run) must still be trusted: each is a ratio vs 100%.
    data = {0.90: [
        (1.0215, 0.8601, 7.1257, 1826.4),
        (1.0174, 0.8549, 5.8718, 1630.8),
    ]}
    d = decide(0.90, data, fstar=0.625, run=5.8718, ctx=1630.8)
    assert d["action"] == "move" and d["hold"] == 0.875, d
    # When a matched window already has 2 pairs, use that window (not the old regime).
    old = pairs(0.70, n=2, run=10, ctx=1000)
    new = pairs(0.88, n=2, run=10, ctx=5000)
    d = decide(0.90, {0.90: old + new}, fstar=0.70, run=10, ctx=5000)
    assert d["action"] == "move" and abs(d["best_edp"] - 0.88) < 1e-9


def test_probe_worse_returns_to_best():
    data = {0.80: pairs(0.745, n=2), 0.775: pairs(0.770, n=2)}
    d = decide(0.775, data, fstar=0.65, probing=True, probe_from=0.80)
    assert d["action"] in ("backoff", "settle") and d["hold"] == 0.80 and d["settled"]
    assert d["probing"] is False


def test_probe_better_continues():
    data = {0.80: pairs(0.760, n=2), 0.775: pairs(0.740, n=2)}
    d = decide(0.775, data, fstar=0.65, probing=True, probe_from=0.80)
    assert d["action"] == "move" and d["hold"] == 0.75 and not d["settled"]
    assert d["probing"] is False


def test_probe_better_fit_disagrees_settles():
    data = {0.80: pairs(0.760, n=2), 0.775: pairs(0.740, n=2)}
    d = decide(0.775, data, fstar=0.90, probing=True, probe_from=0.80)
    assert d["action"] == "settle" and d["hold"] == 0.775 and d["settled"]


def test_next_probe_alternates():
    lvl, d = next_probe(0.80, last_probe_dir=None)
    assert (lvl, d) == (0.775, "down")
    lvl, d = next_probe(0.80, last_probe_dir="down")
    assert (lvl, d) == (0.825, "up")
    lvl, d = next_probe(0.80, last_probe_dir="up")
    assert (lvl, d) == (0.775, "down")
    # At the floor, only up is possible.
    lvl, d = next_probe(0.50, last_probe_dir=None)
    assert (lvl, d) == (0.525, "up")
    # At 0.975, only down is possible.
    lvl, d = next_probe(0.975, last_probe_dir=None)
    assert (lvl, d) == (0.95, "down")


def test_does_not_revisit_known_worse_neighbor():
    data = {0.80: pairs(0.745, n=2), 0.775: pairs(0.770, n=2)}
    d = decide(0.80, data, fstar=0.65)
    assert d["action"] == "settle" and d["hold"] == 0.80


def test_step_size_is_025():
    assert STEP == 0.025


if __name__ == "__main__":
    tests = [v for k, v in list(globals().items()) if k.startswith("test_")]
    failed = 0
    for fn in tests:
        try:
            fn()
            print(f"ok  {fn.__name__}")
        except Exception as exc:
            failed += 1
            print(f"FAIL {fn.__name__}: {exc!r}")
    print(f"{len(tests) - failed}/{len(tests)} passed")
    raise SystemExit(failed)
