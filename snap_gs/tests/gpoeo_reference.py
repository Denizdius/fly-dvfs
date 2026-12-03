"""Test oracle: procedural transcription of GPOEO's local search for Obj = "EDP", keeping GPOEO's variable names and
control flow (github.com/ruixueqingyang/GPOEO @37d5a34, EPOpt/PyEPOpt.py L1263-1606, StateReward.py L15-21).
Hardware calls (SetEnergyGear, sleep, MeasureFeature) are replaced by measure(gear) -> reward.
Used only by test_golden.py to check that the event-driven flydvfs_gs.golden produces the same measurement sequence."""
import numpy as np


def IsBetter(Rewaed_A, Rewaed_B, Constraint_A=-1.0, Constraint_B=-1.0, Obj="EDP", threshold=0.05):
    flag = False
    if Obj == "EDP" or Obj == "ED2P":
        if Rewaed_A < Rewaed_B:
            flag = True
    return flag


def gpoeo_local_search(measure, NumGears, tmpGearBegin, PredictedOptGear, RewardDefault, NumGearsCard=None):
    Obj = "EDP"; Threshold = -1.0
    arrayReward = -1 * np.ones(NumGears)
    arrayConstraint = -1 * np.ones(NumGears)
    order = []

    def meas(g):
        arrayReward[g] = measure(g); order.append(g)

    CurrentGear = PredictedOptGear
    meas(CurrentGear)                                                   # L1278-1305
    radius = int(0.10 * (NumGearsCard or NumGears))                    # L1316
    if arrayConstraint[PredictedOptGear] < 0.8 * Threshold:            # L1327
        GearHighDone = True; GearLowDone = False; BetterFactor = 0.85; GearHigh = PredictedOptGear
    elif arrayConstraint[PredictedOptGear] > 1.2 * Threshold:
        GearHighDone = False; GearLowDone = True; BetterFactor = 0.85; GearHigh = PredictedOptGear; GearLow = PredictedOptGear
    else:
        GearHighDone = False; GearLowDone = False; BetterFactor = 0.85; GearHigh = PredictedOptGear
    # upward walk (L1365-1425)
    while GearHighDone == False:
        GearHigh = int(min((NumGears - 1), (GearHigh + radius)))
        CurrentGear = GearHigh
        if arrayReward[CurrentGear] < 0:
            meas(CurrentGear)
        if GearHigh >= NumGears - 1 or False == IsBetter(arrayReward[CurrentGear], arrayReward[PredictedOptGear]):
            GearHighDone = True; break
        elif True == IsBetter(arrayReward[CurrentGear], BetterFactor * arrayReward[PredictedOptGear]):
            GearLow = PredictedOptGear; GearLowDone = True; PredictedOptGear = CurrentGear
    # downward walk (L1430-1492)
    if GearLowDone == False:
        GearLow = PredictedOptGear
    while GearLowDone == False:
        GearLow = int(max(tmpGearBegin, (GearLow - radius)))
        CurrentGear = GearLow
        if arrayReward[CurrentGear] < 0:
            meas(CurrentGear)
        if GearLow <= tmpGearBegin or False == IsBetter(arrayReward[CurrentGear], arrayReward[PredictedOptGear]):
            GearLowDone = True; break
        elif True == IsBetter(arrayReward[CurrentGear], BetterFactor * arrayReward[PredictedOptGear]):
            GearHigh = PredictedOptGear; GearHighDone = True; PredictedOptGear = CurrentGear
        if arrayReward[CurrentGear] / RewardDefault < 0.75:
            break
    # golden section (L1497-1606)
    Ratio = (1 + np.sqrt(5)) / 2
    if GearHigh - PredictedOptGear > PredictedOptGear - GearLow:
        GearMiddle = np.round(GearLow + Ratio / (1 + Ratio) * (GearHigh - GearLow)).astype(int)
    else:
        GearMiddle = np.round(GearLow + 1 / (1 + Ratio) * (GearHigh - GearLow)).astype(int)
    CurrentGear = GearMiddle
    if arrayReward[CurrentGear] < 0:
        meas(CurrentGear)
    TryCount = 0
    while GearHigh - GearLow >= 7 and TryCount <= 5:
        if GearHigh - GearMiddle > GearMiddle - GearLow:
            GearTry = np.round(GearMiddle + 1 / (1 + Ratio) * (GearHigh - GearMiddle)).astype(int)
        else:
            GearTry = np.round(GearMiddle - 1 / (1 + Ratio) * (GearMiddle - GearLow)).astype(int)
        CurrentGear = GearTry
        if arrayReward[CurrentGear] < 0:
            meas(CurrentGear)
            TryCount += 1
        if True == IsBetter(arrayReward[GearTry], arrayReward[GearMiddle]):
            if GearMiddle < GearTry:
                GearLow = GearMiddle
            else:
                GearHigh = GearMiddle
            GearMiddle = GearTry
        else:
            if GearMiddle < GearTry:
                GearHigh = GearTry
            else:
                GearLow = GearTry
    measured = np.flatnonzero(arrayReward >= 0)
    best = int(measured[np.argmin(arrayReward[measured])])            # reduction R2: argmin of measured points
    return order, best, (int(GearLow), int(GearMiddle), int(GearHigh))


def gpoeo_final_smoothing(measured_E, measured_T, NumGears):
    """Literal transcription of GPOEO's final smoothing for Obj EDP, stable state (PyEPOpt.py L1613-1674 + StateReward GetArrayReward /
    SelectOptGear L61-69). measured_E / measured_T: dict gear -> energy / time. GPOEO's arrays hold 0 for unmeasured gears (filter > 0).
    One difference on purpose: the lower end of the evaluation range is the lowest measured gear (GPOEO: max(16, lowest), its own floor)."""
    arrayEnergySIMPLE = np.zeros(NumGears); arrayTimeSIMPLE = np.zeros(NumGears)
    for g in measured_E:
        arrayEnergySIMPLE[g] = measured_E[g]; arrayTimeSIMPLE[g] = measured_T[g]
    tmpEnergySIMPLE = arrayEnergySIMPLE[arrayEnergySIMPLE > 0]
    tmpTimeSIMPLE = arrayTimeSIMPLE[arrayEnergySIMPLE > 0]
    arrayAllGear = np.arange(NumGears).astype(int)
    tmpArrayGear = arrayAllGear[arrayEnergySIMPLE > 0]
    f_Energy = np.poly1d(np.polyfit(tmpArrayGear, tmpEnergySIMPLE, 3))
    f_Time = np.poly1d(np.polyfit(tmpArrayGear, tmpTimeSIMPLE, 3))
    tmpArrayGear = np.arange(np.min(tmpArrayGear), np.max(tmpArrayGear) + 1, 1)
    EnergySmooth = f_Energy(tmpArrayGear); TimeSmooth = f_Time(tmpArrayGear)
    RewardSmooth = EnergySmooth * TimeSmooth                      # GetReward / GetArrayReward, Obj EDP, stable
    tmpIndex = np.argmin(RewardSmooth)                            # SelectOptGear, Obj EDP
    return int(tmpArrayGear[tmpIndex])
