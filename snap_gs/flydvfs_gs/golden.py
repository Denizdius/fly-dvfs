"""GPOEO online local search (golden-section over SM clock gears), pure logic: no NVML, no clock, no time.

Source (one paper + its code): F. Wang, W. Zhang, S. Lai, M. Hao, Z. Wang, "Dynamic GPU Energy Optimization for Machine
Learning Training Workloads", IEEE TPDS 2022, DOI 10.1109/TPDS.2021.3137867, sec. 4.3.4 "Online Local Search".
Code: github.com/ruixueqingyang/GPOEO, commit 37d5a340ca30 (2023-07-05), EPOpt/PyEPOpt.py WorkMode() and
EPOpt/StateReward.py. Line numbers below refer to that commit.

What is transcribed (objective "EDP"; GPOEO's code supports Obj="EDP", StateReward.py L261-263):
  - IsBetter(A, B) for EDP = A < B, no tolerance                         StateReward.py L15-21
  - start: measure the start gear (GPOEO: XGBoost-predicted gear)      PyEPOpt.py L1278-1305
  - radius = int(0.10 * NumGears) (memory clock at its high gear)       PyEPOpt.py L1315-1318
    NumGears = all SM gears of the card (min clock .. max clock)        PyEPOpt.py L927, PowerManager.cpp L89
  - Obj EDP: Threshold = -1 (L968-969) and Constraint = -1 (StateReward L260), so the test
    Constraint[pred] < 0.8*Threshold (L1327) is true: GearHighDone = True, GearLowDone = False,
    BetterFactor = 0.85, GearHigh = pred -> only the downward bracket walk runs   PyEPOpt.py L1327-1331
  - downward walk                                                       PyEPOpt.py L1430-1492
        GearLow = pred
        loop: GearLow = max(GearBegin, GearLow - radius); measure if new
              if GearLow <= GearBegin or not IsBetter(R[GearLow], R[pred]): done
              elif IsBetter(R[GearLow], 0.85 * R[pred]): GearHigh = pred; pred = GearLow
              if R[GearLow] / RewardDefault < 0.75: stop walking (GearLow stays)          L1489-1491
  - golden section                                                      PyEPOpt.py L1497-1606
        Ratio = (1 + sqrt 5) / 2
        GearMiddle = round(GearLow + Ratio/(1+Ratio)*(GearHigh-GearLow)) if GearHigh-pred > pred-GearLow
                     else round(GearLow + 1/(1+Ratio)*(GearHigh-GearLow)); measure if new
        TryCount = 0
        while GearHigh - GearLow >= 7 and TryCount <= 5:
            GearTry = round(GearMiddle + 1/(1+Ratio)*(GearHigh-GearMiddle)) if GearHigh-GearMiddle > GearMiddle-GearLow
                      else round(GearMiddle - 1/(1+Ratio)*(GearMiddle-GearLow))
            if new: measure, TryCount += 1
            if IsBetter(R[GearTry], R[GearMiddle]): (GearLow = GearMiddle if GearMiddle < GearTry else GearHigh = GearMiddle); GearMiddle = GearTry
            else: GearHigh = GearTry if GearMiddle < GearTry else GearLow = GearTry
  - rounding: np.round (half to even) == Python round() on floats.

Agreed reductions (Deniz t420u):
  R1  no XGBoost start: the start gear is the top gear (100 % of max), so the walk covers 100 % downward to the floor.
  R2  no final smoothing fit (GPOEO fits degree-3 polynomials to the measured E and T, PyEPOpt.py L1613-1674):
      the result is the argmin of the measured rewards of this search (GPOEO's SelectOptGear for EDP is an argmin,
      StateReward.py L61-69, applied here to the measured points instead of the smoothed ones).

Decided by Deniz (DECISIONS.md, t420u answers): the 0.75 rule is OFF (Q1); gears = NVML supported clocks (Q3);
MAX_LOOPS is ours, safety only (Q11). Restarts always start at the 100 % gear (Q4, decided in the controller).
"""
from __future__ import annotations
import math

GOLDEN_RATIO = (1 + math.sqrt(5)) / 2   # PyEPOpt.py L1499
RADIUS_FRAC = 0.10                       # PyEPOpt.py L1316 (0.15 only when the memory clock is lowered; we never lower it)
BETTER_FACTOR = 0.85                     # PyEPOpt.py L1331 (Obj EDP branch); also L1337/1343/1362
MIN_INTERVAL = 7                         # PyEPOpt.py L1543: while GearHigh - GearLow >= 7
MAX_TRY = 5                              # PyEPOpt.py L1543: TryCount <= 5 (=> at most 6 new gears inside the golden loop)
LOW_STOP = 0.75                          # PyEPOpt.py L1489. For Obj EDP GPOEO's RewardDefault is the constant 1.0 (L1048),
                                         # so the rule depends on the reward's units: inert for E*T per period (J*s >> 1),
                                         # always firing for the aperiodic Power/IPS^2 reward. Deniz Q1: OFF. The controller
                                         # passes reward_default=None (rule inactive, = GPOEO stable-state EDP behaviour).
MAX_LOOPS = 200                          # ours: safety bound on loop iterations without a new measurement (never hit in tests)


def is_better(a, b):
    """StateReward.IsBetter for Obj EDP (L15-21): strictly smaller reward."""
    return a < b


def radius_for(n_card_gears):
    return int(RADIUS_FRAC * n_card_gears)


def local_search(start, floor, radius, R, reward_default, log):
    """Generator. Yields a gear index that must be measured; the caller stores the reward in R[idx] and resumes.
    start: start gear index (pred); floor: lowest allowed gear index (GPOEO tmpGearBegin);
    R: dict gear -> reward (EDP per token), fresh for every search (GPOEO resets its arrays at RESTART, L1263-1276);
    reward_default: callable returning the denominator of the 0.75 rule, or None -> rule inactive (see LOW_STOP); log: list that receives the search events.
    Returns (via StopIteration.value) the selected gear = argmin of the measured rewards (reduction R2)."""
    pred = start
    if pred not in R:
        log.append(("measure", "start", pred))
        yield pred
    # Obj EDP branch, L1327-1331
    gear_high, high_done, low_done = pred, True, False
    # (upward walk L1365-1425 is skipped because GearHighDone is True for Obj EDP)
    gear_low = pred                                   # L1431-1432
    while not low_done:                               # L1434
        gear_low = int(max(floor, gear_low - radius))  # L1436
        if gear_low not in R:                         # L1438 (arrayReward < 0)
            log.append(("measure", "walk", gear_low))
            yield gear_low
        if gear_low <= floor or not is_better(R[gear_low], R[pred]):          # L1470
            low_done = True
            log.append(("walk_end", gear_low, pred, "floor" if gear_low <= floor else "not better than pred"))
            break
        elif is_better(R[gear_low], BETTER_FACTOR * R[pred]):                 # L1474
            gear_high = pred; high_done = True; pred = gear_low               # L1475-1477
            log.append(("pred_move", pred, gear_high))
        if reward_default() is not None and R[gear_low] / reward_default() < LOW_STOP:   # L1489
            log.append(("walk_end", gear_low, pred, "reward/default < 0.75"))
            break
    # golden section, L1497-1606
    if gear_high - pred > pred - gear_low:                                    # L1501
        mid = int(round(gear_low + GOLDEN_RATIO / (1 + GOLDEN_RATIO) * (gear_high - gear_low)))
    else:
        mid = int(round(gear_low + 1 / (1 + GOLDEN_RATIO) * (gear_high - gear_low)))
    log.append(("bracket", gear_low, mid, gear_high, pred))
    if mid not in R:                                                          # L1508
        log.append(("measure", "middle", mid))
        yield mid
    tries = 0; loops = 0
    while gear_high - gear_low >= MIN_INTERVAL and tries <= MAX_TRY:          # L1543
        loops += 1
        if loops > MAX_LOOPS:
            log.append(("safety_stop", gear_low, mid, gear_high)); break
        if gear_high - mid > mid - gear_low:                                  # L1544
            g = int(round(mid + 1 / (1 + GOLDEN_RATIO) * (gear_high - mid)))
        else:
            g = int(round(mid - 1 / (1 + GOLDEN_RATIO) * (mid - gear_low)))
        if g not in R:                                                        # L1551
            log.append(("measure", "golden", g))
            yield g
            tries += 1                                                        # L1576
            loops = 0
        if is_better(R[g], R[mid]):                                           # L1584
            if mid < g:
                gear_low = mid
            else:
                gear_high = mid
            mid = g
        else:
            if mid < g:
                gear_high = g
            else:
                gear_low = g
        log.append(("golden", gear_low, mid, gear_high, tries))
    best = min(sorted(R), key=R.get)       # reduction R2: argmin of measured; ties -> lowest gear (np.argmin over gear-ordered arrays, StateReward L68)
    log.append(("result", best, R[best], len(R)))
    return best


class Search:
    """Event-driven wrapper: want() -> gear index to measure (or None when finished), report(idx, reward)."""
    def __init__(self, start, floor, radius, reward_default=None):
        self.R = {}; self.log = []; self.start = start; self.floor = floor; self.radius = radius
        self.reward_default = reward_default      # None -> 0.75 rule inactive; a number -> rule active with that denominator
        self.gen = None; self.pending = None; self.result = None

    def want(self):
        if self.result is not None:
            return None
        if self.pending is None:
            if self.gen is None:
                self.gen = local_search(self.start, self.floor, self.radius, self.R, lambda: self.reward_default, self.log)
            try:
                self.pending = next(self.gen)
            except StopIteration as e:
                self.result = e.value
                return None
        return self.pending

    def report(self, idx, reward):
        assert idx == self.pending, (idx, self.pending)
        self.R[idx] = reward
        self.pending = None
        return self.want()

    @property
    def done(self):
        return self.result is not None
