"""Score the context-split measurement.

For each locked longbench run, keep decode steps after the SM lock has followed.
Split those steps into the first third and the last third of the decode sequence.
Report step time and joules per decode token in each third, then the 0.85/0.90
ratio of those two thirds. A later window that slows more, for little extra
energy saved, is the case where one clock for the whole run is a compromise.
"""
import csv
import statistics
import sys
from pathlib import Path

ROOT = Path(sys.argv[1] if len(sys.argv) > 1 else "~/fly-dvfs-grokbot/ctxsplit_logs/2B")


def load_nvml(path):
    ts, ps = [], []
    with path.open() as f:
        for row in csv.DictReader(f):
            ts.append(float(row["t"]))
            ps.append(float(row["power_w"]))
    return ts, ps


def power_at(ts, ps, t):
    if not ts:
        return None
    lo, hi = 0, len(ts) - 1
    while lo < hi:
        mid = (lo + hi) // 2
        if ts[mid] < t:
            lo = mid + 1
        else:
            hi = mid
    i = lo
    if i > 0 and abs(ts[i - 1] - t) < abs(ts[i] - t):
        i -= 1
    if abs(ts[i] - t) > 0.3:
        return None
    return ps[i]


def applied_clock(cap_path):
    for line in cap_path.read_text().splitlines():
        if " applied " in f" {line} " or "applied " in line:
            parts = line.split()
            # t applied sustained=.. frac=.. target=.. t_after_first_step=..
            t = float(parts[0])
            fields = dict(p.split("=", 1) for p in parts[2:] if "=" in p)
            return t, fields
    return None, {}


def decode_steps(steps_path, lock_t):
    rows = list(csv.DictReader(steps_path.open()))
    out = []
    for i, row in enumerate(rows):
        t = float(row["t"])
        if lock_t is not None and t < lock_t:
            continue
        try:
            ratio = float(row["prefill_ratio"]) if row["prefill_ratio"] else 0.0
        except ValueError:
            continue
        dec = int(row["decode_tokens"])
        nreq = int(row["n_reqs"])
        if ratio > 0.1 or dec <= 0 or nreq <= 0:
            continue
        if i + 1 >= len(rows):
            continue
        dt = float(rows[i + 1]["t"]) - t
        if dt <= 0 or dt > 2:
            continue
        ctx = int(row["ctx_sum"]) / nreq
        out.append((t, dt, dec, ctx, nreq))
    return out


def summarize(name, steps, ts, ps):
    if len(steps) < 30:
        print(f"{name}: only {len(steps)} decode steps")
        return None
    n = len(steps)
    bands = {"early": steps[: n // 3], "late": steps[-n // 3 :]}
    print(f"\n{name}  decode steps {n}")
    got = {}
    for band, chunk in bands.items():
        dts, jpts, ctxs = [], [], []
        for t, dt, dec, ctx, _nreq in chunk:
            pw = power_at(ts, ps, t + 0.5 * dt)
            if not pw:
                continue
            dts.append(dt / dec)
            jpts.append(pw * dt / dec)
            ctxs.append(ctx)
        got[band] = (statistics.median(dts), statistics.median(jpts), statistics.median(ctxs), len(dts))
        sec, joul, ctx, k = got[band]
        print(f"  {band:5} n={k:5}  ctx={ctx:8.0f}  ms/tok={sec * 1e3:7.3f}  J/tok={joul:7.4f}  product={sec * joul:.6e}")
    return got


def main():
    runs = {}
    for path in sorted(ROOT.glob("longbench_b256_o2000_f*")):
        lock_t, fields = applied_clock(path / "cap.txt")
        steps = decode_steps(path / "steps.csv", lock_t)
        ts, ps = load_nvml(path / "nvml.csv")
        label = f"{path.name} sustained={fields.get('sustained', '?')} target={fields.get('target', '?')}"
        runs[path.name] = summarize(label, steps, ts, ps)
    a = runs.get("longbench_b256_o2000_f90")
    b = runs.get("longbench_b256_o2000_f85")
    if not a or not b:
        return
    print("\n0.85 relative to 0.90")
    for band in ("early", "late"):
        dt = b[band][0] / a[band][0]
        jp = b[band][1] / a[band][1]
        print(f"  {band:5}  time {100 * (dt - 1):+6.1f}%   energy {100 * (jp - 1):+6.1f}%   product {100 * (dt * jp - 1):+6.1f}%")


if __name__ == "__main__":
    main()
