"""f3ol: start of the decode search when the first clock window was measured during prefill.

f3 starts at 0.90 x the clock of the first 1.5 s. If those seconds are prefill and the card is power limited there (H100 at 400 W), the window
shows the prefill clock, which can be far below the decode clock; the decode search, which only walks down, then starts too low and cannot recover.
Rule: when most clock samples of the window fall in prefill steps AND the start could be more than one search radius too low (compared with the
start at the maximum clock), decode stays uncapped until its own clock was measured for the same 1.5 s
(prefill meanwhile runs at f3's start cap). Otherwise f3's start is kept as it is."""
from __future__ import annotations
import bisect
import statistics as st


def prefill_share(steps, times):
    """steps: [(t_start, is_prefill)] in time order; times: clock sample times. Share of the samples taken during a prefill step."""
    ts = [s[0] for s in steps]
    hit = [steps[i - 1][1] for i in (bisect.bisect_right(ts, t) for t in times) if i > 0]
    return sum(hit) / len(hit) if hit else 0.0


def needs_own_clock(share, start, start_at_max, radius):
    return share > 0.5 and start_at_max - start > radius


class DecodeClock:
    """Collects busy clock samples of settled decode steps (>= settle_s after the last prefill step)."""
    def __init__(self, measure_s, min_samples, settle_s):
        self.measure_s = measure_s; self.min_samples = min_samples; self.settle_s = settle_s
        self.time = 0.0; self.mhz = []; self.pf_end = None

    def step(self, t, dt, is_pf, mhz):
        """mhz: busy clock samples taken during this step"""
        if is_pf:
            self.pf_end = t + max(dt, 0.0)
        elif self.pf_end is None or t - self.pf_end >= self.settle_s:
            self.time += dt; self.mhz += mhz

    def clock(self, timeout=False):
        """decode clock in MHz, or None while there is not enough data"""
        if len(self.mhz) >= self.min_samples and (timeout or self.time >= self.measure_s):
            return int(st.median(self.mhz))
        return None
