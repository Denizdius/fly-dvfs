"""Online, card-agnostic clock control by measuring the job's own response.

The fraction map in mapping.py guesses how much a clock cut will cost from a
compute/memory ratio. On a card like the RTX 5090 that guess is wrong: decode
is not memory bound and every MHz costs time. This module measures the cost
directly instead.

Every control window (about 1 s) it reads
  * work rate R: DRAM bytes per second from the CUPTI PM sampler. For a
    fixed phase of the job, bytes moved per token are fixed, so R tracks
    tokens per second without touching the engine.
  * power P: from NVML total-energy counter differences.
It keeps a reference R_ref and P_ref from short unlocked windows taken every
few windows, so slow workload drift (batch draining, prompt mix) does not
masquerade as slowdown.

Levels are fractions of the clock the card actually holds under load
(sustained clock, measured during the startup delay), or fractions of the
default power limit, so the same setting means the same thing on any card.

Policy: hill-climb. Go one level deeper while the measured slowdown stays
under half the budget and energy per byte improves; step back up when the
slowdown exceeds the budget, and block that level until the phase changes.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, default))
    except ValueError:
        return default


def _env_levels(name: str, default: str) -> list[float]:
    raw = os.environ.get(name, default)
    return [float(x) for x in raw.replace(";", ",").split(",") if x.strip()]


@dataclass
class ProbeConfig:
    budget: float = 0.05          # allowed slowdown vs unlocked reference
    levels: list[float] = field(default_factory=lambda: [1.0, 0.97, 0.94, 0.91, 0.88, 0.85, 0.82, 0.79])
    ref_every: int = 6            # one unlocked reference window every N windows
    ema: float = 0.5              # weight of the newest window in the per-level estimate
    min_windows: int = 2          # windows at a level before it may move deeper
    phase_jump: float = 0.20      # relative change of R_ref that counts as a new phase
    block_s: float = 30.0         # how long a level that broke the budget stays blocked
    down_margin: float = 0.5      # go deeper only while slowdown < down_margin * budget
    objective: str = "budget"     # "budget" or "edp": minimise epb * (1/(1-slow))**k under the budget
    k: float = 1.0                # delay exponent for the edp objective
    eps: float = 0.005            # minimum objective improvement to keep descending

    @classmethod
    def from_env(cls) -> "ProbeConfig":
        c = cls()
        c.budget = _env_float("FLYDVFS_BUDGET", c.budget)
        c.levels = _env_levels("FLYDVFS_LEVELS", ",".join(str(x) for x in c.levels))
        if not c.levels or c.levels[0] != 1.0:
            c.levels = [1.0] + [x for x in c.levels if x != 1.0]
        c.ref_every = int(_env_float("FLYDVFS_REF_EVERY", c.ref_every))
        c.ema = _env_float("FLYDVFS_EMA", c.ema)
        c.min_windows = int(_env_float("FLYDVFS_MIN_WINDOWS", c.min_windows))
        c.phase_jump = _env_float("FLYDVFS_PHASE_JUMP", c.phase_jump)
        c.block_s = _env_float("FLYDVFS_BLOCK_S", c.block_s)
        c.down_margin = _env_float("FLYDVFS_DOWN_MARGIN", c.down_margin)
        c.objective = os.environ.get("FLYDVFS_OBJECTIVE", c.objective)
        c.k = _env_float("FLYDVFS_K", c.k)
        c.eps = _env_float("FLYDVFS_EPS", c.eps)
        return c


class ProbeController:
    """Pure decision logic. Feed (t, level, rate, power); get the next level index."""

    def __init__(self, cfg: ProbeConfig) -> None:
        self.cfg = cfg
        self.level = 0            # level we are exploiting (0 = unlocked)
        self.r_ref: float | None = None
        self.p_ref: float | None = None
        self.slow: dict[int, float] = {}
        self.epb: dict[int, float] = {}
        self.windows_at: int = 0
        self.blocked_until: dict[int, float] = {}
        self.since_ref = 0
        self.last_reason = "start"

    def _new_phase(self) -> None:
        self.slow.clear()
        self.epb.clear()
        self.blocked_until.clear()

    def observe(self, t: float, applied: int, rate: float, power: float) -> int:
        """Record one window measured at level index `applied`; return the next level index."""
        c = self.cfg
        if rate <= 0 or power <= 0:
            self.last_reason = "idle"
            return self.level
        if applied == 0:
            if self.r_ref is not None and abs(rate / self.r_ref - 1.0) > c.phase_jump:
                self._new_phase()
                self.last_reason = "ref phase change"
            else:
                self.last_reason = "ref"
            a = 0.5 if self.r_ref is not None else 1.0
            self.r_ref = rate if self.r_ref is None else (1 - a) * self.r_ref + a * rate
            self.p_ref = power if self.p_ref is None else (1 - a) * self.p_ref + a * power
            self.since_ref = 0
            if self.level == 0:
                # Nothing measured yet below unlocked: try the first cut.
                if 1 < len(c.levels) and self.blocked_until.get(1, -1) <= t:
                    self.level = 1
                    self.windows_at = 0
            return self.level
        if self.r_ref is None or self.p_ref is None:
            self.last_reason = "need ref"
            return 0
        self.since_ref += 1
        s = 1.0 - rate / self.r_ref
        e = (power / rate) / (self.p_ref / self.r_ref)
        w = c.ema
        self.slow[applied] = s if applied not in self.slow else (1 - w) * self.slow[applied] + w * s
        self.epb[applied] = e if applied not in self.epb else (1 - w) * self.epb[applied] + w * e
        if applied == self.level:
            self.windows_at += 1
        sl = self.slow[applied]
        nxt = self.level
        if c.objective == "edp":
            return self._edp_step(t, applied, sl)
        if sl > c.budget:
            self.blocked_until[applied] = t + c.block_s
            nxt = max(0, applied - 1)
            self.last_reason = f"slow {sl:+.3f} > budget, up"
        elif (sl < c.down_margin * c.budget and self.epb[applied] < 1.0
              and self.windows_at >= c.min_windows and applied + 1 < len(c.levels)
              and self.blocked_until.get(applied + 1, -1) <= t):
            nxt = applied + 1
            self.last_reason = f"slow {sl:+.3f} epb {self.epb[applied]:.3f}, down"
        else:
            self.last_reason = f"slow {sl:+.3f} epb {self.epb[applied]:.3f}, hold"
        if nxt != self.level:
            self.level = nxt
            self.windows_at = 0
        if self.since_ref >= c.ref_every:
            return 0  # one reference window, then back to self.level
        return self.level

    def objective(self, i: int) -> float | None:
        if i == 0:
            return 1.0
        if i not in self.slow:
            return None
        s = min(self.slow[i], 0.5)
        return self.epb[i] * (1.0 / (1.0 - s)) ** self.cfg.k

    def _edp_step(self, t: float, applied: int, sl: float) -> int:
        c = self.cfg
        j = self.objective(applied)
        jup = self.objective(applied - 1)
        nxt = self.level
        if sl > c.budget or (jup is not None and j is not None and j > jup + c.eps and self.windows_at >= c.min_windows):
            self.blocked_until[applied] = t + c.block_s
            nxt = max(0, applied - 1)
            self.last_reason = f"J {j:.3f} vs up {jup if jup is None else round(jup, 3)} slow {sl:+.3f}, up"
        elif (self.windows_at >= c.min_windows and applied + 1 < len(c.levels)
              and self.blocked_until.get(applied + 1, -1) <= t
              and (jup is None or j is None or j < jup - c.eps)):
            nxt = applied + 1
            self.last_reason = f"J {j:.3f} slow {sl:+.3f}, down"
        else:
            self.last_reason = f"J {j:.3f} slow {sl:+.3f}, hold"
        if nxt != self.level:
            self.level = nxt
            self.windows_at = 0
        if self.since_ref >= c.ref_every:
            return 0
        return self.level
