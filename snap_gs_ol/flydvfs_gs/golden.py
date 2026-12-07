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
  R2  (reinstated, Deniz t426: "bring back GPOEO's cubic smoothing fit"): the final gear is chosen as GPOEO does,
      PyEPOpt.py L1613-1674 + StateReward.SelectOptGear L61-69: np.polyfit degree 3 of energy and of time over the gear
      index of the measured gears, EDP = E_smooth x T_smooth on every integer gear between the lowest and the highest
      measured gear, argmin (ties -> lowest gear). Units: per token (GPOEO: per period). GPOEO starts that gear range at
      max(16, lowest measured gear) because its gear 16 is its own floor; ours is the lowest measured gear.
      Ours (fallbacks, not in GPOEO): fewer than SMOOTH_MIN_POINTS measured gears, or a non-finite / non-positive smoothed
      value, or a failed fit -> the best measured gear (argmin of the measured rewards).

Decided by Deniz (DECISIONS.md, t420u answers): the 0.75 rule is OFF (Q1); gears = NVML supported clocks (Q3);
MAX_LOOPS is ours, safety only (Q11). Restart start (Deniz t438u/t440u, replaces Q4): local restart at the held cap (GPOEO L700-701), full restart at the 100 % gear (GPOEO re-predicts; no XGBoost here, R1).
"""
from __future__ import annotations
import math
import warnings
import numpy as np

GOLDEN_RATIO = (1 + math.sqrt(5)) / 2   # PyEPOpt.py L1499
RADIUS_FRAC = 0.10                       # PyEPOpt.py L1316 (0.15 only when the memory clock is lowered; we never lower it)
BETTER_FACTOR = 0.85                     # PyEPOpt.py L1331 (Obj EDP branch); also L1337/1343/1362
MIN_INTERVAL = 7                         # PyEPOpt.py L1543: while GearHigh - GearLow >= 7
MAX_TRY = 5                              # PyEPOpt.py L1543: TryCount <= 5 (=> at most 6 new gears inside the golden loop)
LOW_STOP = 0.75                          # PyEPOpt.py L1489. For Obj EDP GPOEO's RewardDefault is the constant 1.0 (L1048),
                                         # so the rule depends on the reward's units: inert for E*T per period (J*s >> 1),
                                         # always firing for the aperiodic Power/IPS^2 reward. Deniz Q1: OFF. The controller
                                         # passes reward_default=None (rule inactive, = GPOEO stable-state EDP behaviour).
SMOOTH_MIN_POINTS = 4                    # ours: a degree-3 fit needs >= 4 measured gears, else the best measured gear
MAX_LOOPS = 200                          # ours: safety bound on loop iterations without a new measurement (never hit in tests)


def is_better(a, b):
    """StateReward.IsBetter for Obj EDP (L15-21): strictly smaller reward."""
    return a < b


def radius_for(n_card_gears):
    return int(RADIUS_FRAC * n_card_gears)


def smooth_select(E, T):
    """GPOEO final smoothing (PyEPOpt.py L1613-1674) on per-token energy E and per-token time T (dicts gear -> value).
    Returns (gear, info). gear is None (and info['why'] says why) when our fallback applies."""
    gs = np.array(sorted(E), dtype=int)
    if len(gs) < SMOOTH_MIN_POINTS:
        return None, dict(why=f"{len(gs)} measured gears < {SMOOTH_MIN_POINTS}")
    e = np.array([E[g] for g in gs], float); t = np.array([T[g] for g in gs], float)
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error")
            f_e = np.poly1d(np.polyfit(gs, e, 3)); f_t = np.poly1d(np.polyfit(gs, t, 3))
    except Exception as exc:       # RankWarning, LinAlgError
        return None, dict(why=f"fit failed: {exc!r}")
    grid = np.arange(int(gs.min()), int(gs.max()) + 1, 1)
    es, ts = f_e(grid), f_t(grid)
    if not (np.all(np.isfinite(es)) and np.all(np.isfinite(ts))):
        return None, dict(why="non-finite smoothed value")
    if np.any(es <= 0) or np.any(ts <= 0):
        return None, dict(why="non-positive smoothed value")
    edp = es * ts
    k = int(np.argmin(edp))                      # StateReward.SelectOptGear (EDP): argmin, first = lowest gear
    return int(grid[k]), dict(smooth_edp=float(edp[k]), range=[int(grid[0]), int(grid[-1])], coef_e=f_e.coeffs.tolist(), coef_t=f_t.coeffs.tolist())


def local_search(start, floor, radius, R, reward_default, log, ET=None, extra_probe=0, ceil=None, tie=0.0):
    """Generator. Yields a gear index that must be measured; the caller stores the reward in R[idx] and resumes.
    start: start gear index (pred); floor: lowest allowed gear index (GPOEO tmpGearBegin);
    R: dict gear -> reward (EDP per token), fresh for every search (GPOEO resets its arrays at RESTART, L1263-1276);
    ET: dict gear -> (energy per token, time per token) of the measured gears, or None (final = argmin of R);
    reward_default: callable returning the denominator of the 0.75 rule, or None -> rule inactive (see LOW_STOP); log: list that receives the search events.
    ceil: None = GPOEO (Obj EDP: no upward walk). A gear index = upward probe (ours, f135 / code review #5): after the start
          trial, measure one radius up (at most ceil); if it is better the load is compute-bound, so walk up while better and
          bracket [last worse-or-start .. first not-better-or-ceil]; else keep that gear as the top of the bracket and walk down.
    tie: 0 = GPOEO (strict <). > 0 = noise floor (ours, f13all / code review #3): the downward walk stops only when the lower gear
          is clearly worse (reward > pred x (1 + tie)), and the upward probe moves only when the higher gear is clearly better
          (reward < pred x (1 - tie)). The golden section and the final smoothing are unchanged.
    Returns (via StopIteration.value) the selected gear: GPOEO's smoothed argmin (R2), else the argmin of the measured rewards."""
    pred = start
    probe_left = extra_probe                          # fix 1: extra walk steps allowed after 'not better than pred' (0 = GPOEO)
    if pred not in R:
        log.append(("measure", "start", pred))
        yield pred
    # Obj EDP branch, L1327-1331
    gear_high, high_done, low_done = pred, True, False
    # (upward walk L1365-1425 is skipped because GearHighDone is True for Obj EDP)
    gear_low = pred                                   # L1431-1432
    if ceil is not None and pred < ceil:              # ours (f135, code review #5): one upward probe; ceil None = GPOEO
        g_up = int(min(ceil, pred + radius))
        if g_up not in R:
            log.append(("measure", "up_probe", g_up))
            yield g_up
        if R[g_up] < R[pred] * (1 - tie):             # higher clock is (clearly) better: compute-bound, walk up while better
            gear_low = pred; pred = g_up
            log.append(("up_move", pred, gear_low))
            while pred < ceil:
                g_up = int(min(ceil, pred + radius))
                if g_up not in R:
                    log.append(("measure", "up_walk", g_up))
                    yield g_up
                if R[g_up] < R[pred] * (1 - tie):
                    gear_low = pred; pred = g_up
                    log.append(("up_move", pred, gear_low))
                else:
                    break
            gear_high = g_up if g_up > pred else pred
            low_done = True                           # no downward walk: the gear below the start was already not better
            log.append(("up_end", gear_low, pred, gear_high))
        else:
            gear_high = g_up                          # bracket top = the probed gear; the downward walk follows as usual
            log.append(("up_end", gear_low, pred, gear_high, "not better than start"))
    while not low_done:                               # L1434
        gear_low = int(max(floor, gear_low - radius))  # L1436
        if gear_low not in R:                         # L1438 (arrayReward < 0)
            log.append(("measure", "walk", gear_low))
            yield gear_low
        not_better = not is_better(R[gear_low], R[pred]) if tie <= 0 else R[gear_low] > R[pred] * (1 + tie)   # tie: noise floor (#3)
        if gear_low <= floor or not_better:                                   # L1470
            if gear_low > floor and probe_left > 0:                           # fix 1 (Deniz approved, t450u): one extra walk step
                probe_left -= 1
                log.append(("extra_probe", gear_low, pred))
                continue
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
    best_meas = min(sorted(R), key=R.get)  # ties -> lowest gear (np.argmin over gear-ordered arrays, StateReward L68)
    best = best_meas
    if ET is not None and any(None in ET.get(g, (None, None)) for g in R):
        log.append(("smooth_fallback", best_meas, "energy/time per token missing"))
    elif ET is not None:
        sg, info = smooth_select({g: v[0] for g, v in ET.items() if g in R}, {g: v[1] for g, v in ET.items() if g in R})
        if sg is None:
            log.append(("smooth_fallback", best_meas, info["why"]))
        else:
            best = sg
            log.append(("smooth", sg, best_meas, info["smooth_edp"], info["range"]))
    log.append(("result", best, R.get(best), len(R)))
    return best


class Search:
    """Event-driven wrapper: want() -> gear index to measure (or None when finished), report(idx, reward)."""
    def __init__(self, start, floor, radius, reward_default=None, smooth=True, extra_probe=0, ceil=None, tie=0.0):
        self.R = {}; self.ET = {} if smooth else None; self.log = []; self.start = start; self.floor = floor; self.radius = radius
        self.reward_default = reward_default      # None -> 0.75 rule inactive; a number -> rule active with that denominator
        self.gen = None; self.pending = None; self.result = None
        self.extra_probe = extra_probe            # fix 1 (0 = GPOEO walk stop rule)
        self.tie = tie                            # noise floor for walk/probe decisions (0 = GPOEO strict <)
        self.ceil = ceil                          # f135 upward probe ceiling gear (None = GPOEO, no upward walk)

    def want(self):
        if self.result is not None:
            return None
        if self.pending is None:
            if self.gen is None:
                self.gen = local_search(self.start, self.floor, self.radius, self.R, lambda: self.reward_default, self.log, self.ET, self.extra_probe, self.ceil, self.tie)
            try:
                self.pending = next(self.gen)
            except StopIteration as e:
                self.result = e.value
                return None
        return self.pending

    def report(self, idx, reward, e=None, t=None):
        """reward = measured EDP per token; e, t = its energy per token and time per token (for the final smoothing fit)."""
        assert idx == self.pending, (idx, self.pending)
        self.R[idx] = reward
        if self.ET is not None:
            self.ET[idx] = (e, t) if e is not None and t is not None else (None, None)
        self.pending = None
        return self.want()

    @property
    def done(self):
        return self.result is not None
