# GPOEO online local search — exact logic, with line references

Source paper: F. Wang, W. Zhang, S. Lai, M. Hao, Z. Wang, "Dynamic GPU Energy Optimization for Machine Learning Training
Workloads", IEEE TPDS 2022, DOI 10.1109/TPDS.2021.3137867 (arXiv 2201.01684), §4.3.4 "Online Local Search".
Code: https://github.com/ruixueqingyang/GPOEO, commit `37d5a340ca30bdb245d0e694dbaa83505a9c5418` (2023-07-05 22:16 +0800
= 17:16 Istanbul), MIT. File paths are relative to the repository root. All line numbers refer to that commit.

## 1. Gears (step granularity)
- A gear is one SM clock step: `SetEnergyGear(g)` locks min = max = `MinSMClk + SMClkStep*g`.
  - Source: PerformanceMeasurement/PowerManager.cpp L190-194, L224 (`nvmlDeviceSetGpuLockedClocks(dev, clk, clk)`).
- RTX 3080 Ti values (PowerManager.cpp L23-26):
  - MinSMClk 210, MaxSMClk 2010, SMClkStep 15 MHz.
  - `SMClkGearCount = (2010-210)/15 + 1 = 121` (L89).
  - Paper §5.1.1: "We treat each SM clock frequency as an SM clock gear".
- Lowest searched gear: `tmpGearBegin = (ClockLowerBound - MinSMClk)/SMClkStep` with ClockLowerBound = 450 MHz for the 3080 Ti, so gear 16 (EPOpt/PyEPOpt.py L1102-1103).
- After every gear change the code sleeps 4 s ("make the frequency take effect and stabilise"; PyEPOpt.py L1283, L1378, L1441, L1511, L1554, L1679).

## 2. Objective and comparison
- `Obj = "EDP"`: stable (periodic) state reward = Energy × Time of one period (EPOpt/StateReward.py L261-263).
  - Aperiodic state reward = Power / (IPS/1e10)² (L264-270).
- `IsBetter(A, B)` for EDP/ED2P is `A < B`, strictly, with no tolerance (StateReward.py L15-21).
- `SelectOptGear` for EDP = argmin; ties go to the first (lowest) gear (StateReward.py L61-69, argmin at L68).
- For EDP: `Threshold = -1.0` (PyEPOpt.py L968-969), `Constraint = -1.0` (StateReward.py L260) and `RewardDefault = 1.0` (PyEPOpt.py L1048; only Energy/Performance measure a default reward, L1049-1092).

## 3. Search, step by step (`WorkMode`, EPOpt/PyEPOpt.py)

**Setup**
1. On RESTART, all per-gear arrays are reset to -1, meaning not measured (L1263-1276).
2. The predicted gear `pred` is measured (L1278-1305). It comes from XGBoost; we drop that (reduction R1).
3. `radius = int(0.10*NumGears)` if the memory clock is ≥ its 4th gear (the default high clock), else `int(0.15*NumGears)` (L1315-1318).
   - `NumGears` = all gears of the card, so 3080 Ti radius = 12 gears = 180 MHz.
4. Bracket flags:
   - For EDP, `Constraint[pred] < 0.8*Threshold` is `-1 < -0.8` = true. So `GearHighDone = True`, `GearLowDone = False`, `BetterFactor = 0.85`, `GearHigh = pred` (L1327-1331).
   - The upward walk (L1365-1425) therefore never runs for EDP. It runs only in the non-RESTART branch (L1350-1363, re-entry after an interruption).

**Downward walk (L1430-1492; 15 % test L1474, pred move L1475-1477, 0.75 rule L1489)**
```
GearLow = pred
loop:
    GearLow = max(tmpGearBegin, GearLow - radius); measure it if not yet measured
    if GearLow <= tmpGearBegin or not IsBetter(R[GearLow], R[pred]):
        GearLowDone = True; break
    elif IsBetter(R[GearLow], 0.85*R[pred]):           # at least 15 % better
        GearHigh = pred; GearHighDone = True; pred = GearLow
    if R[GearLow] / RewardDefault < 0.75: break        # L1489
```
- The walk compares against `pred`. `pred` only moves when a gear is at least 15 % better. A smaller gain keeps walking down against the old `pred`.

**Golden section (L1497-1606: Ratio L1499, middle L1500-1504, loop L1543, GearTry L1544-1547, TryCount L1576, comparison L1584)**
```
Ratio = (1+sqrt 5)/2
GearMiddle = round(GearLow + Ratio/(1+Ratio)*(GearHigh-GearLow))   if GearHigh-pred > pred-GearLow
           = round(GearLow + 1/(1+Ratio)*(GearHigh-GearLow))       otherwise
measure GearMiddle if new
TryCount = 0
while GearHigh - GearLow >= 7 and TryCount <= 5:                   # L1543
    GearTry = round(GearMiddle + 1/(1+Ratio)*(GearHigh-GearMiddle))   if GearHigh-GearMiddle > GearMiddle-GearLow
            = round(GearMiddle - 1/(1+Ratio)*(GearMiddle-GearLow))    otherwise
    if new: measure, TryCount += 1                                    # repeats do not count
    if IsBetter(R[GearTry], R[GearMiddle]):
        GearLow = GearMiddle if GearMiddle < GearTry else (GearHigh = GearMiddle); GearMiddle = GearTry
    else:
        GearHigh = GearTry if GearMiddle < GearTry else (GearLow = GearTry)
```
- **Tolerance:** the search stops when the interval is under 7 gears (105 MHz on the 3080 Ti).
- **Max extra tries:** `TryCount <= 5`, so at most 6 new gears inside the loop, plus the middle gear.
- Rounding uses `np.round` (round half to even).

**Selection (L1613-1674)**
- Degree-3 `np.polyfit` of the measured E(g) and T(g) (and IPS/instructions in the aperiodic case; L1622-1649), then `SelectOptGear` on the smoothed curve over the range of measured gears (L1674). Reinstated in flydvfs_gs (Deniz t426, replacing the earlier reduction R2): `golden.smooth_select` fits degree-3 polynomials to energy per token and time per token over the gear index of the measured gears, forms EDP = E_smooth × T_smooth on every integer gear from the lowest to the highest measured gear (GPOEO: from max(16, lowest), 16 being its own floor gear) and takes the argmin (first = lowest). Ours, not in GPOEO: fewer than 4 measured gears, a failed fit or a non-finite / non-positive smoothed value → the best measured gear. Checked against a literal transcription on 2000 random sets (tests/test_gs_changes.py).
- The chosen gear is then set (sleep 4 s).

## 4. Restart rule (`MeasureUntilUnstable`, PyEPOpt.py L514-720)
- After the search, power is measured window by window (one period, or a fixed time).
  - A 2-element deque keeps the minimum and maximum of the window-mean power since the search ended (L526, L645-660).
  - mean = (min+max)/2.
- If `(max-min)/mean > PowerError` (0.18 when the state was periodic/stable, 0.3 otherwise; L517-520), the state is unstable (L693):
  - unless the SM is periodically unused (L698);
  - if the fluctuation is < `ReFullMeasureThreshold = 0.5` (L522, L700-705): **local restart**. `pred` = the last searched gear, `LocalSearchState = "RESTART"`.
  - otherwise: **full restart**. Prediction and search are redone from scratch (L706-711).
- Because of §3 step 4, a local restart for EDP only searches downward from the held gear.
- Paper Fig. 3 step 8: "If the fluctuation of energy characteristics exceeds the threshold, another optimization process will start."

## 5. Mapping in flydvfs_gs (golden.py = §3, __main__.py = hook, trials, §4)

| GPOEO | flydvfs_gs | status |
|---|---|---|
| XGBoost-predicted start gear | start = 100 % gear | agreed reduction R1 |
| cubic smoothing + argmin (E and T of one period) | same fit on energy per token and time per token; argmin of E·T over integer gears between the lowest and highest measured gear | as GPOEO (Deniz t426); fallbacks to the best measured gear are ours |
| gears = every supported SM clock | every NVML supported clock (at max memory clock) in [60 %, 100 %] of max; apl21: 301 card gears, 130 in range, 7.5 MHz steps | as GPOEO (Q3 approved) |
| NumGears for the radius = all card gears | `int(0.10 × n_card_gears)`; apl21 30 gears = 225 MHz = 9.3 % of max | as GPOEO |
| 0.15 radius when the memory clock is low | never used (the memory clock is never changed) | as GPOEO |
| tmpGearBegin 450 MHz | floor gear = lowest clock ≥ 60 % of max | agreed range |
| BetterFactor 0.85, IsBetter strict, golden ratio, `>= 7`, `TryCount <= 5`, rounding | identical; checked against a literal transcription (tests/gpoeo_reference.py) on 5000 random cases | as GPOEO |
| upward walk skipped for EDP | skipped | as GPOEO inside a search; a local restart starts at the held cap, a full restart at 100 % (Deniz t438u/t440u, replaces Q4) |
| 0.75 rule with RewardDefault = 1.0 | inactive | Deniz Q1: OFF |
| min = max lock | our plumbing locks [0, cap]; 100 % = unlocked | Q5 approved |
| 4 s sleep after a switch | 0.3 s settle | our guardrail G2 (Q2: stays 0.3 s; clock-follow latency logged) |
| last 2 detected periods of the power/instruction trace, or a fixed 4 s (L791-843) | whole detected periods of the phase's running count, at least 5 s (ceil(5 s / T) × T); fixed 5 s when no period < 15 s is found | G3: the period detection is GPOEO's idea, the running count as its source and the 5 s floor are ours (Deniz t426) |
| E·T per period | EDP per token = (J/token)·(s/token) | our guardrail G3 |
| TestSMUtil failure → retry | removed: no trial is discarded for load changes inside it (GPOEO has none); min/max running count is only logged | G4 removed (Deniz t426) |
| power fluctuation > 0.3 → restart (local < 0.5, full ≥ 0.5) | same rule on 5 s windows of **power only** at the cap; local restart (< 0.5) starts its search at the held cap (L700-701); full restart (≥ 0.5) starts at 100 % (GPOEO re-predicts, L706-711; no XGBoost here = R1). The running-count and tokens/s legs are removed (they are still logged) | G5, power only (Deniz t438u/t440u) |
| — | per-phase search, short-run memory, capping from the first hook step | our guardrails G1, G6, G7 |
| — | (disabled) search restarted when an accepted trial's mean running count differs > 50 % from the search's first trial | ours, Q7: OFF (Deniz t438u/t440u, part of "power only") |
| — | prefill follows the decode cap; it gets its own search only when the median prefill wave (>= 3 waves) lasts > 1 s | ours, Deniz Q9 |
| — | MAX_LOOPS = 200 loop iterations without a new gear → stop (never reached) | ours, safety only |
| — | summary: a restart still searching at workload end → reported cap = result of the last finished search, `restart_unfinished = true` | ours, reporting only (Deniz t438u, fix 1) |
| period detection, ±10 % refinement | the refined period is clamped to [0.5 s, 15 s] | ours, fix 6 (Deniz t440u) |

## 6. Change log
- 2026-12-03 (Deniz t426, applied t431): G4 removed; Q7 threshold 50 %; trial window = whole detected periods of the running count, ≥ 5 s; GPOEO's cubic smoothing reinstated (R2 dropped). Fixed: `reuse=True` was logged (and stored in the summary) for a stored entry that held no caps, after which the run searched anyway; reuse now needs a stored cap.
- 2026-12-04 (Deniz t438u/t440u): drift monitor on power only (running-count and tokens/s legs removed); Q7 disabled; local restart starts at the held cap and keeps it applied while it searches, full restart at 100 %; summary reports the last finished search when a restart is unfinished ("restart unfinished"); period refinement clamped to [0.5 s, 15 s].
