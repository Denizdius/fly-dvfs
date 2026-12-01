"""h7 neighbor-pair EDP search (pure logic, no NVML; imported by __main__ and by the offline simulator).

Levels are fractions of the card's MAX SM clock (A100 1410, RTX 4070 Ti 3150, RTX PRO 6000 2430).
One comparison = repeated A/B pairs of the current hold H vs one neighbor C (never a block at 100%).
Each accepted pair gives g = 1 - EDP(C)/EDP(H) (EDP per scheduler step for decode, per prefill token
for prefill). Decision after >= min_pairs pairs, with mean m and 95% CI half-width h = z*sd/sqrt(n):
  move to C       if m >= thr and m - h > 0              (C better by >= thr, CI excludes 0)
  reject C        if m + h < thr, or n >= max_pairs      (C confirmed not better by thr, or inconclusive)
  else            one more pair.
Descent: free first jump to `start`, then C = H - big (5%); once a confirmed move gained < small_below (2%)
the step becomes small (2.5%). A rejected 5% neighbor is retried at 2.5% before stopping. After the descent
stops, the upper neighbor H + small is tested only if the last move into H was a 5% step (H+2.5% never
measured) or if no move was made yet (free jump only); it is adopted only with the same confirmation,
and then the search keeps walking up with 2.5% steps (never back down within that search).
Floor `floor` (0.50), ceiling `ceil` (0.975: no block ever runs at 100%). Settled until recheck()
(the caller triggers it when the running count or context changes by more than 20%)."""
from __future__ import annotations
import math
import statistics as st


class Search:
    def __init__(self, start=0.90, floor=0.50, ceil=0.975, big=0.05, small=0.025, small_below=0.02,
                 thr=0.005, z=1.96, min_pairs=2, max_pairs=6, same=None):
        self.hold = round(start, 4)
        self.floor, self.ceil, self.big, self.small = floor, ceil, big, small
        self.small_below, self.thr, self.z = small_below, thr, z
        self.min_pairs, self.max_pairs = min_pairs, max_pairs
        self.same = same or (lambda a, b: False)   # same(a, b): both levels snap to the same MHz
        self.state = "search"        # search | settled
        self.mode = "down"           # down | up
        self.step = big
        self.last_move_step = None   # step size of the move that brought us to hold (None = free jump)
        self.up_ok = True            # an up test is still allowed for this hold
        self.gains = []              # accepted pair gains of the current comparison
        self.cand = None
        self.moves = 0
        self.log = []                # (event, hold, cand, n, mean, half)

    # ---------- helpers ----------
    def _neighbor(self, direction, step):
        c = self.hold
        for _ in range(8):
            c = round(c + direction * step, 4)
            if c < self.floor - 1e-9 or c > self.ceil + 1e-9:
                return None
            if not self.same(c, self.hold):
                return c
        return None

    def stats(self):
        n = len(self.gains)
        if n == 0:
            return 0, None, None
        m = st.mean(self.gains)
        h = self.z * st.stdev(self.gains) / math.sqrt(n) if n >= 2 else float("inf")
        return n, m, h

    def _settle(self, why):
        self.state = "settled"; self.cand = None; self.gains = []
        self.log.append(("settle", self.hold, None, 0, None, None, why))
        return "settle"

    # ---------- API ----------
    def next_cand(self):
        """Neighbor to test against hold, or None (settled / nothing left to test)."""
        if self.state != "search":
            return None
        if self.cand is None:
            if self.mode == "down":
                self.cand = self._neighbor(-1, self.step)
                if self.cand is None and self.step > self.small:          # floor: try the half step
                    self.step = self.small; self.cand = self._neighbor(-1, self.step)
                if self.cand is None:
                    self._to_up_or_settle("floor reached")
                    return self.cand if self.state == "search" else None
            else:
                self.cand = self._neighbor(+1, self.small)
                if self.cand is None:
                    self._settle("ceiling reached"); return None
        return self.cand

    def _to_up_or_settle(self, why):
        if self.up_ok and (self.last_move_step is None or self.last_move_step > self.small + 1e-9):
            self.mode = "up"; self.cand = None; self.gains = []
            self.log.append(("try_up", self.hold, None, 0, None, None, why))
            if self.next_cand() is None:
                return "settle"
            return "try_up"
        return self._settle(why)

    def add(self, gain):
        """Record one accepted pair (gain = 1 - EDP(cand)/EDP(hold)). Returns the event name."""
        if self.state != "search" or self.cand is None:
            return "ignored"
        self.gains.append(gain)
        n, m, h = self.stats()
        if n < self.min_pairs:
            return "pair"
        if m >= self.thr and m - h > 0:
            prev = self.hold; self.hold = self.cand; self.moves += 1
            moved_step = round(abs(self.hold - prev), 4)
            self.log.append(("move", prev, self.hold, n, m, h, self.mode))
            self.last_move_step = moved_step; self.cand = None; self.gains = []
            if self.mode == "down":
                if m < self.small_below:
                    self.step = self.small
                self.up_ok = True
            else:
                self.up_ok = False          # keep walking up with 2.5% steps; never go back down this search
            return "move"
        if m + h < self.thr or n >= self.max_pairs:
            why = "not better" if m + h < self.thr else "inconclusive"
            self.log.append(("reject", self.hold, self.cand, n, m, h, why))
            self.cand = None; self.gains = []
            if self.mode == "up":
                return self._settle("upper neighbor " + why)
            if self.step > self.small + 1e-9:
                self.step = self.small
                return "refine"
            return self._to_up_or_settle("lower neighbor " + why)
        return "pair"

    def recheck(self, why="load change"):
        """Load changed (> 20%): search again around hold with 2.5% steps, down first then up."""
        self.state = "search"; self.mode = "down"; self.step = self.small
        self.cand = None; self.gains = []; self.up_ok = True; self.last_move_step = self.big  # allow one up test
        self.log.append(("recheck", self.hold, None, 0, None, None, why))

    def drop_comparison(self, why):
        """Forget the gains of the running comparison (phase change, abandon)."""
        self.gains = []
