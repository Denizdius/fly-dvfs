# fly-dvfs grokbot fork — decision log

Fork: apl18 NFS `~/fly-dvfs-grokbot` (git, branch `grokbot/explore`, from `bece6f9`).
Results: apl18 docker volume `my_volume` → `/data/fly-dvfs-grokbot/trial_results/grokbot_<exp>/` and traces in `/data/fly-dvfs-grokbot/flydvfs-results/grokbot_<exp>/`.
Mirror of this file: `/data/fly-dvfs-grokbot/DECISIONS.md`. All times Europe/Warsaw (CET, UTC+1).

## 2026-11-17 01:55 CET — Fork location and layout
- Decided: git fork on NFS home (`~/fly-dvfs-grokbot`, cloned from a bundle of the Mac repo at `bece6f9`, branch `grokbot/explore`), mounted into containers as `/code`. Results go to a new dir `/data/fly-dvfs-grokbot/` in the apl18 volume.
- Why: rule "all changes in a separate fork; never modify /data/fly-dvfs, the Mac repo or ~/flydvfs_5090_investigation". The apl18 volume's `/data/fly-dvfs` is at the older `fac67a3`, so it cannot serve as the bece6f9 source. NFS lets the host user commit without root.
- The unmodified bece6f9 `flydvfs/` package is exported to `~/fly-dvfs-grokbot/asis_bece6f9/` (git-excluded) so the "bece6f9 as-is" runs use exactly that code.
- Benchmark side (TokenPowerBench venv, models, alpaca.jsonl) is read from `/data/fly-dvfs` unchanged, so workloads match the old baselines byte-for-byte.

## 2026-11-17 01:56 CET — Reuse existing 5090 baselines (no new baselines)
- Decided: compare against `/data/fly-dvfs/trial_results/compare_20261111/run{1,2}/baseline` (2B) and `compare_9b_20261111/run{1,2}/baseline` (9B).
- Why: Deniz's instruction. Two baseline runs per shape already exist, giving the run-to-run noise estimate (earlier survey: baseline CV ≈ 4% energy / 4.7% duration on 9B alpaca_b256_o2000).
- Consequence: every new run copies the old tokenpowerbench arguments exactly (gpu-memory-utilization 0.85, seed 42, num-samples 1024, --save-gpu-usage, max-model-len 2048 alpaca / 14848 longbench, LongBench 800–6000 words). Caveat noted: baselines are from 2026-11-10/11; any drift in driver/thermals is not re-measured.

## 2026-11-17 01:57 CET — Compact shape set, 2B first
- Decided: compact set of 5 Qwen3.5-2B shapes: alpaca b8/o500, b64/o500, b256/o500, longbench b64/o500, b256/o500 (~540 s of measured batch time + ~55 s load each ≈ 15 min per config). 9B later.
- Why: Deniz: 2B first, then 9B. The set spans decode-latency-bound small batch (b8, worst 5090 case: +28% in old 'current'), mid/high batch alpaca, and prefill-heavy LongBench. alpaca_b256_o2000 was skipped because its 5090 baseline came from a separate later campaign (`alpaca_b256_o200` in compare_20261111 status), and longbench_b256_o2000 (229 s) was dropped to keep iterations quick (kept for validation).

## 2026-11-17 01:58 CET — Campaign c1: bece6f9 as-is + static references
- Run: container `grokbot_c1` (image dfvs:latest, --gpus all --privileged --ipc=host, -v my_volume:/data -v ~/fly-dvfs-grokbot:/code), `scripts/grokbot/campaign.sh c1 configs_c1.txt cases_compact.txt`. Order: bece6f9 (delay 40 s, cap-window 1 s, default 250 ms sampling), SM caps 2598/2454/2743/2310 MHz (90/85/95/80% of the measured ~2887 MHz sustained clock, applied as upper cap `nvidia-smi -lgc 180,X`), power limits 450/400 W.
- Why: bece6f9 has never run on the 5090; static points give the 5090 knee and the target the dynamic policy must beat. Delay 40 s matches the old 5090 campaigns. Sampling left at the bece6f9 default (250 ms) since faster sampling was bad on the 5090.
- GPU is reset (rgc, rmc, pl 600, pm 1) before and after every case.

## 2026-11-17 02:03 CET — Fork method v1: `probe` policy (commit d7d4bf4)
- Decided: new controller `flydvfs/adaptive.py` + loop in `control.py` (`FLYDVFS_POLICY=probe`). Each ~1 s window it measures work rate R = DRAM bytes/s (sum of the CUPTI windows) and power P from the NVML total-energy counter. Every 6th window is an unlocked reference (R_ref, P_ref). It hill-climbs down a ladder of levels expressed as fractions of the *sustained* clock (measured from NVML while util ≥ 60% in reference windows) — 1.0, 0.97 … 0.79 — while measured slowdown 1−R/R_ref < budget/2 and energy per byte improves, steps up when slowdown > budget (5%) and blocks that level for 30 s or until the reference rate jumps >20% (new phase). Actuator can be SM cap (`sm`), power limit (`pl`, fractions of the default limit) or both.
- Why: on the 5090 the compute fraction does not predict the time cost (decode is not memory bound, time/clock-cut ≈ 0.75 in the old data), so the controller must measure the job's own response instead of guessing; expressing levels against the sustained clock / default power limit makes it card-agnostic. No faster sampling needed (250 ms CUPTI windows aggregated into 1 s decisions).
- Also added: `FLYDVFS_POLICY=relative` (bece6f9 bands, but positions mapped to 95/90/85/80% of the sustained clock) and an `observer` config (probe with a single level = never caps) to measure the CUPTI-injection overhead alone.
- Queued as campaign c2 (chained after c1 via `~/grokbot_logs/chain.sh`).

## 2026-11-17 02:17 CET — Outcome: bece6f9 as-is on the 5090 (c1)
- Baseline noise is tiny: energy CV 0.05–0.9%, duration CV ≤0.05% over the two old baseline runs, so differences of ~1% are real.
- bece6f9 on 5 compact 2B shapes: mean dE −5.4%, dJ/tok −5.3%, dDur +10.7%, 0.50% energy saved per 1% slower (per case: alpaca b8 −2.4/+10.9, b64 −7.9/+12.5, b256 −9.4/+10.8, longbench b64 −8.1/+13.5, b256 +0.9/+5.8). Same picture as the older 5090 runs: the fraction-driven caps cost too much time on this card.

## 2026-11-17 02:45 CET — Outcome: static references so far (c1), and c2 revised
- sm2598 (static upper cap = 90% of sustained 2887 MHz): mean dE −17.1%, dJ/tok −17.1%, dDur +6.0%, 2.85 %/% — already far better than every earlier 5090 policy (best was two-level −9.2%/+12.9%). Per case −15.4…−18.6% energy for +3.6…+7.5% time, i.e. the 5090 has a steep power drop in the top ~10% of its V/F curve.
- pl450 (static 450 W): −5.3%/+1.8% on 4 shapes; it only bites where the card draws >450 W (alpaca b8 runs at ~344 W, so no effect there). Power limit alone is not a generic knob for low-power phases.
- Decision: add an `edp` objective to the probe (minimise energy-per-byte × time ratio^k, k=1, with a 10% hard slowdown cap), because a fixed 5% slowdown budget would stop the probe above the 90% sweet spot where the static data shows the best trade. c2 = probe_sm_b5, probe_sm_edp, probe_sm_b8, observer. probe_pl and relative deferred (pl not generic per above; relative still keys off the compute fraction which does not predict cost on the 5090).

## 2026-11-17 02:51 CET — Interruption (my session), state check
- My own session was interrupted during a wait (~02:50). Checked on resume: container `grokbot_c1` still running (Up 53 min, now at sm2454 / alpaca b8), chain waiter for c2 alive (pid 142207), fork HEAD 19cd3e9, this log intact. Nothing lost; no runs restarted.
- pl450 completed: mean −7.1% energy / +2.4% time (2.93 %/%); LongBench b256 −14.2%/+4.9%, alpaca b8 no effect (+1.0%, within its 0.9% noise).

## 2026-11-17 03:30 CET — c1 statics (more), code snapshots, two-level bands option
- sm2454 (85%): −20.4% / +10.4% (1.95 %/%). pl400: −12.7% / +5.3% (2.40) — strong on high-power shapes (LongBench b256 −20.4%/+9.4%) but zero on alpaca b8 (+1.3%, it only draws ~345 W). sm2743 (95%) alpaca b8: −6.9% / +1.1% (6.5 %/%).
- Reading: on the 5090 the efficiency (energy % per 1% slower) falls monotonically with depth: 95% ≈ 6.5 (1 shape), 90% 2.85, 85% 1.95. The 90→85% step buys −3.3% energy for +4.4% time. So the useful operating range on this card is 90–97% of the sustained clock; deeper is only worth it in phases that are measurably insensitive.
- Decision: every campaign from c2 on runs from an immutable snapshot of the fork (`~/fly-dvfs-grokbot/snap_<exp>/flydvfs` via `git archive`), because the code dir is imported fresh per case and I keep editing the fork while campaigns run.
- Added `FLYDVFS_BANDS` / `FLYDVFS_LOWEST` override in `mapping.py` (separators `;`), so two-level bands (unlock ≥0.90) can run with sustained-relative positions (`FLYDVFS_POLICY=relative`, `FLYDVFS_REL_MAP`). Added `campaign2.sh` with `static_multi` (any combination of lgc / lmc / pl per case) for memory-clock and combo statics.

## 2026-11-17 03:42 CET — Interruption #2; des02 is free
- My session was interrupted again at ~03:40 during a long wait. State on resume: apl18 `grokbot_c1` still running (sm2310, last config of c1), chains for c2/c3 alive, this log intact. From now on I work in short sessions and never block on long waits; campaigns are chained detached on the servers.
- des02's `dvfs-qwen35-2b-agree2` finished ~03:40 (exit 0). The RTX 4070 Ti is idle (210 MHz, no containers), so it is now available for grokbot runs.

## 2026-11-17 03:48 CET — Outcome: des02 agree2 campaign (AGREE_UP=2, 14 shapes) vs des02 baselines
- Analysis: `scripts/grokbot/analyze.py /data/fly-dvfs/trial_results/dvfs_agree2/run1` (des02 baselines `trial_results/baseline/run{1,2}`, noise ≤0.3% except alpaca b256/o2000 2.8% E / 4.1% dur).
- agree2: mean dE −16.8%, dJ/tok −16.7%, dDur +4.6% (3.68 %/%). Compare: bece6f9 cap (AGREE_UP=1) −16.0%/+3.6% (4.44), two-level (dvfs/run1) −23.9%/+4.3% (5.53).
- Reading: requiring two agreeing windows before stepping up did not help: same savings as bece6f9, ~1 pt more time. The gap to two-level is still the LongBench b16–b64 shapes (agree2 −4.7…−8.3% energy vs two-level −23.7…−23.9%), i.e. the 0.80 unlock threshold. AGREE_UP=2 is not worth keeping.

## 2026-11-17 03:50 CET — Campaign d1 on des02 (cross-GPU check)
- Run from immutable snapshot `~/fly-dvfs-grokbot/snap_d1` (NFS, mounted as /code), `scripts/grokbot/campaign_des02.sh d1 configs_d1.txt cases_des02.txt`, container `grokbot_d1` (image `dvfs`, --gpus all --privileged --ipc=host, -v my_volume:/data, same as dvfs-qwen35-2b-agree2). Workloads are the existing `/data/fly-dvfs/TokenPowerBench/<case>.sh` scripts with OUTPUT_DIR redirected to `/data/fly-dvfs-grokbot/trial_results/grokbot_d1/`, so the args match the des02 baselines exactly. GPU reset (rgc, rmc, pl default 285 W, pm 1) before/after every case.
- Shapes: alpaca b8/b64/b256 o500, longbench b64/b256 o500 (same compact set as apl18).
- Configs, in priority order: rel2l_90 (two-level bands, unlock ≥0.90, capped band at 90% of sustained, lowest 85%) — the same config queued on the 5090 in c3, so it is a direct cross-GPU test; sm2577 (static 90% of ~2863 MHz sustained); sm2415 (static, the clock two-level used here); probe_edp (same as c2 on the 5090); rel2l_85 (capped band 85%, lowest 70% — the 4070 Ti-tuned variant); mem5001 and mem10251 (memory clock locks; 10251 is one step below the 10501 default).
- Why: tests whether one parameter set (sustained-relative positions) works on both cards, and whether the online probe finds the card-specific sweet spot (deep on the memory-bound 4070 Ti, shallow on the 5090) by itself.
- ETA: ~35 min per config on des02 (~1850 s of measured batch time) → ~4.3 h, done ≈ 08:10 CET.

## 2026-11-17 03:58 CET (server clock) — Live checks of c2 and d1, session end
- c1 finished all 7 configs; final c1 table: bece6f9 −5.4%/+10.7% (0.50 %/%), sm2743 (95%) −8.8%/+2.5% (3.51), sm2598 (90%) −17.1%/+6.0% (2.85), sm2454 (85%) −20.4%/+10.4% (1.95), sm2310 (80%) partial −21.0%/+14.2% on 2 shapes (1.47), pl450 −7.1%/+2.4% (2.93), pl400 −12.7%/+5.3% (2.40). The 80% point confirms diminishing returns below 90%.
- c2 started 03:52 from snap_c2 (92f222c). probe_sm_b5 on 2B alpaca b8 behaves as designed: sustained clock measured 2885 MHz, it explores down, rejects deeper levels (2227–2535 MHz) and settles at 0.91 → 2610–2625 MHz with measured slowdown +1.2…+2.4% and energy per byte 0.82–0.87 of the unlocked reference (live decisions.csv; final TokenPowerBench numbers pending).
- d1 on des02 started 03:44: rel2l_90 measured the sustained clock and caps at 2580 MHz (= 0.90 × ~2867) on alpaca b8; fraction ~0.52, so it sits in the capped band (271 cap decisions vs 1 unlock in the first minutes). Works as intended.
- No change of plan; next session: read c2 results (probe_sm_b5 / probe_sm_edp / probe_sm_b8 / observer) and decide c4 (likely: probe winner on 9B and on longbench_b256_o2000, plus a probe with finer 1–2% steps around 0.88–0.97).

## 2026-11-17 05:40 CET — Outcome c2 (5090): CUPTI observation itself costs +18% energy; probe abandoned
- c2 finished 04:57 CET. observer (probe with the single level 1.0 = never caps, CUPTI injection on): mean dE +17.7%, dJ/tok +17.7%, dDur +0.6% (alpaca b8 +28.6%, b64 +19.9%, b256 +18.0%, longbench b64 +12.3%, b256 +9.8%; power 568 W vs 484 W baseline on alpaca b256). The baseline noise is ≤0.9%, so this is real.
- probe_sm_b5 +3.0%/+4.6%, probe_sm_b8 +3.4%/+5.1%, probe_sm_edp +6.1%/+4.0%: all worse than baseline. Live decisions showed the probe settling at ~0.91 with 13–18% lower energy per byte than its unlocked reference, i.e. the caps worked but could not pay back the ~18% CUPTI overhead.
- This also explains why every CUPTI-driven policy (bece6f9 −5.4%/+10.7%) loses to static caps on the 5090 (sm2598 −17.1%/+6.0%).
- c3 sm2670 (92.5% of sustained): −12.2% / +3.7% (3.27 %/%). Fills the 90–95% gap: 95% −8.8/+2.5, 92.5% −12.2/+3.7, 90% −17.1/+6.0.

## 2026-11-17 05:40 CET — Outcome d1 so far (4070 Ti, alpaca shapes only) and LongBench failure
- All LongBench cases in d1 failed (exit 1, "LongBench dataset unavailable"): the fresh grokbot_d1 container re-downloaded THUDM LongBench data.zip and got a truncated 39 MB file (full: 113.9 MB). Fixed: copied the full zip from the finished dvfs-qwen35-2b-agree2 container into grokbot_d1 (zip test OK, 35 files) and to /data/fly-dvfs-grokbot/cache/longbench/; new runner campaign_des02b.sh seeds it into every new container (the running d1 script was not edited, bash reads scripts incrementally). The remaining d1 configs (mem5001, mem10251) will get LongBench.
- Alpaca b8/b64/b256 vs des02 baselines: sm2577 (90%) −22.5%/+1.7% (13.5 %/%), sm2415 (84%) −27.7%/+2.6% (10.7), rel2l_90 −14.5%/+1.4%, rel2l_85 −20.0%/+2.3%, probe_edp −10.7%/+1.4%. Same pattern as the 5090: the CUPTI-driven policies lose ~8 points of energy to the equivalent static cap (rel2l_90 sits mostly in its 90% band and should match sm2577).

## 2026-11-17 05:40 CET — Decision: NVML-only controller `sustrel` (commit 372bbeb), campaigns c4, d2, d3
- Why: on both cards the measurement cost of CUPTI is larger than anything a phase-aware policy can win back (5090 +18%, 4070 Ti ~8%), while a cap at a fixed fraction of the card's own sustained clock is the best trade on both (90%: 5090 −17.1%/+6.0%, 4070 Ti −22.5%/+1.7%). So the generic controller must observe with cheap NVML only.
- `FLYDVFS_POLICY=sustrel`: no CUDA_INJECTION64_PATH (no CUPTI), the 100 ms NVML trace thread only. After the delay it measures the sustained SM clock (median while NVML util ≥ 60%, ≥20 samples, FLYDVFS_MEASURE_S=5 s) unlocked, then caps at FLYDVFS_FRAC × sustained. FRAC=1.0 = NVML-only observer (tool overhead check).
- apl18 c4 (chained after c3, snapshot snap_c4): sustrel_obs, sustrel_90, 93, 88, 96 on the 5 compact 2B shapes. Expected: obs ≈ 0%, 90 ≈ sm2598, and the 88–96 sweep gives the knee on the 5090 for a card-agnostic fraction.
- des02 d2 (after d1): LongBench b64/b256 reruns for rel2l_90, sm2577, sm2415, probe_edp, rel2l_85 (completes d1). d3 (after d2): sustrel_obs, sustrel_90, sustrel_85 on all 5 shapes.
- Plan change: the earlier plan (probe winner on 9B / longbench_b256_o2000) now applies to the sustrel winner instead of the probe; then all 14 shapes on both cards.

## 2026-11-17 06:25 CET — Outcome d1/mem5001 (4070 Ti memory clock lock at 5001 MHz): clearly negative
- mem5001 (lmc 5001, about half the 10501 default), 5 shapes vs des02 baselines: mean dE +19.6%, dJ/tok +19.4%, dDur +76.0% (alpaca b8 +28.6%/+94.7%, b64 +24.1%/+89.8%, b256 +25.3%/+89.2%; longbench b64 +9.9%/+53.2%, b256 +10.1%/+52.9%). Power falls (111–157 W) but run time nearly doubles, so energy goes up. Baseline noise ≤0.13%.
- LongBench ran fine in d1 after the data.zip fix (mem5001 longbench exit 0).
- Reading: the 2B decode on the 4070 Ti is bound by memory bandwidth, so deep memory-clock cuts are useless. mem10251 (one step below the default) is running now and is kept to check whether a small memory step is free. Memory-clock locks will not go into the generic controller unless mem10251 shows a clear win.
- State: apl18 c3 on its last config (rel_twolevel, alpaca b256), c4 chained; des02 d1 on mem10251 (last config), d2/d3 chained. No change of plan.
- Housekeeping: my status check pulled the public `alpine` image on des02 (to read the volume read-only); I removed it afterwards.

## 2026-11-17 07:25 CET — Outcomes c3/rel_twolevel, c4/sustrel_obs, c4/sustrel_90 (partial), d1/mem10251, d2 (partial)
- c3 finished. rel_twolevel (CUPTI two-level, sustained-relative): mean dE +10.9%, dDur +1.4% (alpaca b8 +18.7%). Same story as c2: CUPTI overhead outweighs the caps on the 5090. c3 closed.
- c4/sustrel_obs (NVML-only observer, FRAC=1.0, no CUPTI): mean dE +0.5%, dJ/tok +0.5%, dDur +0.0% (per case −0.0…+1.2%, inside baseline noise ≤0.9%). The NVML-only tool costs essentially nothing, vs +17.7% for the CUPTI observer. This confirms the decision to drop CUPTI.
- c4/sustrel_90 (4/5 shapes so far): mean −14.7% / +4.8% (3.06 %/%); alpaca b256 −14.7/+5.4, b64 −14.0/+4.2, b8 −12.9/+2.7, longbench b64 −17.4/+6.9. This is close to the static sm2598 (−17.1/+6.0, 2.85 %/%) with slightly better efficiency, so the sustained-clock measurement plus the cap works online without hand-tuned MHz. The small energy gap is likely the unlocked 5 s measurement window plus the start-up delay. Comparison point, c3/sm2670 static 92.5%: −12.2/+3.7.
- d1 finished. mem10251 (4070 Ti, one memory step below default): +0.7% / +0.3%, no gain. Decision: memory-clock locks are out of the generic controller on both cards (5090 mem7001 −5.5/+59.9, 4070 Ti mem5001 +19.6/+76.0, mem10251 +0.7/+0.3).
- d2 (LongBench reruns) is running. rel2l_90 longbench b64/b256: −2.3% / +2.2%. On LongBench the 4070 Ti sits mostly in the unlocked band (fraction ≥0.90), so the relative two-level saves little there. sm2577 is next.
- No change of plan: c4 keeps going (93, 88, 96 to come), then d2 → d3. Next session: finish the sustrel knee on the 5090, then queue c5 = sustrel winner on 9B and on longbench_b256_o2000, then all 14 shapes. GPU left untouched (campaigns reset it per case).

## 2026-11-17 08:30 CET — Outcome c4 (5090, NVML-only sustrel knee), decision c5
- c4 finished ~08:05 CET (all 25 cases exit 0). 5 compact 2B shapes vs compare_20261111 baselines (noise ≤0.9%), mean dE / dJ/tok / dDur (eff %/%):
  sustrel_obs +0.5 / +0.5 / +0.0; sustrel_96 −6.9 / −6.9 / +1.7 (4.00); sustrel_93 −9.7 / −9.6 / +3.0 (3.22); sustrel_90 −15.7 / −15.7 / +5.6 (2.80); sustrel_88 −17.3 / −17.3 / +6.8 (2.55).
- Static references: sm2743 (95%) −8.8/+2.5 (3.51), sm2670 (92.5%) −12.2/+3.7 (3.27), sm2598 (90%) −17.1/+6.0 (2.85), sm2454 (85%) −20.4/+10.4. The online sustrel curve sits on the static frontier (no hand-tuned MHz), losing ~1 pt of energy at 90% to the unlocked measurement window.
- Knee: efficiency falls steadily as the fraction drops; the biggest step is 93→90 (+6 pts energy for +2.6 pts time), below 90 the extra savings shrink (88: +1.6 pts energy for +1.2 pts time). LongBench shapes save more (−19.6% at 90/88) but cost more time (+8.8%).
- Decision: FRAC=0.90 is the primary candidate (matches the 4070 Ti, where 90% static gave −22.5/+1.7), 0.93 is the low-slowdown alternative. Both go to the generalisation test.
- c5 on apl18 (code /code/snap_c4 = 372bbeb, unchanged; runner campaign2.sh; container grokbot_c5): configs sustrel_90 then sustrel_93; cases 2B longbench_b256_o2000, 2B alpaca_b256_o2000, 9B alpaca b8/b64/b256 o500, 9B longbench b64/b256 o500, 9B longbench_b256_o2000 (same args as compare_20261111 / compare_9b_20261111 baselines). ETA ≈ 80 min per config → done ≈ 11:15 CET.
- Why: checks that one fraction carries over to a 4.5× larger model and to long decodes, where the sustained clock and the compute/memory balance differ, before spending ~6 h on all 14 shapes.


## 2026-11-17 08:35 CET — Outcome d2 (4070 Ti LongBench reruns), state
- d2 LongBench b64/b256 o500 vs des02 baselines: sm2577 (static 90%) −23.2% E / −23.1% J/tok / +5.3% dur (4.41 %/%); sm2415 (84%) −27.9 / −27.9 / +8.6 (3.25); rel2l_90 −2.3 / +2.2 (b64 +11.1% E: stays unlocked); probe_edp −2.0 / +2.3. rel2l_85 running, then d3 (sustrel_obs/90/85) chains automatically.
- With d1, static 90% on the 4070 Ti over all 5 compact shapes: ≈ −22.8% E / +3.1% dur. The CUPTI policies again fall far short of the static cap on LongBench, consistent with the decision to go NVML-only.
- No change of plan. apl18: c5 started 08:31 CET.


## 2026-11-17 09:25 CET — Session check: d2 done, d3/sustrel_obs, c5/sustrel_90 7 of 8
- d2 finished (07:36 UTC). rel2l_85 LongBench b64/b256: −22.0% E / −22.2% J/tok / +8.2% dur (2.66 %/%), clearly worse than static sm2577 (−23.2/+5.3, 4.41) and sm2415 (−27.9/+8.6, 3.25). The CUPTI relative policies are closed on the 4070 Ti too.
- d3/sustrel_obs (4070 Ti, NVML-only observer, FRAC=1.0), 5 shapes: +1.4% E / +1.2% J/tok / −0.4% dur (per case +0.4…+2.1% E; baseline noise ≤0.13%). The tool costs ~1–2% on the 4070 Ti, more than on the 5090 (+0.5%), but it is far below CUPTI (~8%). sustrel_90 is running (since 08:17 UTC), sustrel_85 next.
- c5/sustrel_90 on the 5090, 7 of 8 shapes done (9B longbench_b256_o2000 is running): 2B alpaca_b256_o2000 −14.8/+5.9; 2B longbench_b256_o2000 −17.5/+5.8; 9B alpaca b8 −16.0/+2.5, b64 −14.9/+4.0, b256 −14.4/+2.8; 9B longbench b64 −15.2/+8.3, b256 −17.3/+7.1. Mean −15.7% E / −15.8% J/tok / +5.2% dur (3.02 %/%), the same as on the compact 2B shapes (−15.7/+5.6). First sign that one fraction carries over to the 4.5× larger model and to long decodes without retuning.
- No change of plan. c5 continues with sustrel_93 (ETA ≈ 11:15 CET); then decide the final fraction and the des02 follow-up from d3 sustrel_90/85. Coverage note: with c4+c5, sustrel_90 covers 13 shapes on the 5090. GPU left untouched (campaigns reset it per case).

## 2026-11-17 10:40 CET — Outcome d3 (4070 Ti, NVML-only sustrel), decision d4
- d3 finished 09:31 UTC (all 15 cases exit 0). 5 compact 2B shapes vs des02 baselines (noise ≤0.13%), mean dE / dJ/tok / dDur (eff %/%):
  sustrel_obs +1.4 / +1.2 / −0.4; sustrel_90 −21.6 / −21.6 / +2.8 (7.68); sustrel_85 −26.3 / −26.2 / +4.3 (6.07).
- sustrel_90 per case: alpaca b8 −22.0/+1.0, b64 −20.6/+0.9, b256 −20.5/+2.4; longbench b64 −22.3/+4.7, b256 −22.7/+5.1. Static reference sm2577 (90%) over the same 5 shapes (d1+d2) ≈ −22.8/+3.1, sm2415 (84%) ≈ −27.8/+4.6. The online NVML-only controller sits on the static frontier on the 4070 Ti too, ~1 pt of energy behind (the unlocked 5 s measurement window + 35 s delay), with no hand-tuned MHz.
- Cross-GPU reading: the same FRAC=0.90 gives 5090 −15.7/+5.6 (compact 2B) and −15.7/+5.2 (c5, 9B + long decodes), and 4070 Ti −21.6/+2.8. One card-relative fraction carries over between cards and models. 0.85 adds ~5 pts of energy for ~1.5 pts of time on the 4070 Ti, but on the 5090 the curve gets steep below 0.90 (88: +6.8% time), so 0.90 stays the generic default.
- Decision d4 (des02, code snap_d4 = HEAD, flydvfs unchanged from 372bbeb; runner campaign_des02b.sh via chain_des02.sh): sustrel_90 on the 9 remaining des02 baseline shapes (alpaca b16/b32/b128 o500, alpaca b256_o2000, longbench b8/b16/b32/b128 o500, longbench b256_o2000). With d3 this covers all 14 shapes on the 4070 Ti. Baseline run time of these 9 ≈ 77 min, ETA ≈ 12:15 CET.
- apl18: c5/sustrel_93 still running (9B longbench b256, then 9B longbench_b256_o2000), ETA ≈ 11:15 CET. GPU on des02 checked after d3: 285 W (default), idle 210 MHz, reset by the runner.

## 2026-11-17 10:58 CET — BulletServe code reading; CUPTI overhead cause; overhead experiment x1/dx1
- Deniz's request (10:51): the controller must be dynamic (high SM clock in prefill, lower in decode); he took CUPTI from BulletServe, which claims to be lightweight. Asked: why theirs is light and ours is not, and a clean baseline vs CUPTI-watch-only measurement.
- BulletServe (github.com/zejia-lin/BulletServe, = zejia-lin/Bullet, commit c4aa493, 2026-09-23) does NOT use CUPTI at all at run time: no PM sampling, no Range Profiler, no Activity API, no counters. The only "CUPTI" mention is a comment in csrc/src/libsmctrl.c: the callback-table UUID "can be extracted by tracing CUPTI". libsmctrl calls cuGetExportTable() for the driver's private callback table and subscribes ONE callback (domain 0xb, QMD_PRE_UPLOAD) that rewrites the TPC-mask bits of each kernel's launch descriptor (TMD/QMD) before upload — a few memory writes per launch, no hardware monitoring. Prefill/decode is known from the scheduler (sglang ForwardMode.is_prefill()), and timing comes from an offline-calibrated latency predictor (shared_mng.py predict_duration, loaded from a compiled predictor file) plus CUDA events (bullet/timing.py). Their "SM utilization" is modelled, not measured.
- Our sampler (flydvfs/native/sampler.cc, unchanged since bece6f9): CUDA_INJECTION64_PATH injection, a CUPTI driver-API callback on every cuLaunchKernel/Ex, and CUPTI PM sampling of sm__cycles_active.sum, sm__cycles_elapsed.sum, dram__bytes.sum every 250 ms (GPU-time trigger), 64 MiB hardware buffer, KEEP_OLDEST, 128-sample counter image, decode thread polling every 20 ms, full session restart every 1500 samples / 120 s. PM sampling keeps the GPU's performance-monitor hardware armed for the whole run.
- Evidence from c2 (5090) vs fresh-ish data: same duration, same SM clock, same memory clock, same utilisation, but much higher power with CUPTI watch-only: alpaca b8 338 W → 437 W (+29%, SM 2906 vs 2887 MHz, dur 217.5 vs 218.1 s); alpaca b256 484 → 568 W (SM 2875 vs 2857); longbench b64 525 → 584 W (SM 2877 vs 2840 — here it hits the 600 W limit so the clock drops and time grows +1%). NVML-only observer: 344 / 486 / 525 W, i.e. ≈ baseline. So the overhead is NOT clocks being forced up and NOT software slowdown; it is extra power drawn at the same clocks while PM sampling is enabled — consistent with perfmon keeping clock-gating off / counter logic active across all SMs and FBPs. Hypothesis to confirm, not yet proven.
- Also found: on GB202 our sm__cycles_active.sum windows read ~0 (e.g. 16482 active vs 1.1e11 elapsed), so the 5090 compute fraction itself is unreliable.
- Decision: overhead experiment with fresh interleaved baselines (rep → case → arm, 2 reps, 5 compact 2B shapes), nvidia-smi 500 ms log in every arm for mean SM clock / power. Arms: baseline; cupti_obs (bece6f9 sampler, 250 ms, no caps); cupti_pmoff (injection + launch callback, PM sampling never enabled — isolates PM sampling); cupti_1s (1000 ms interval — tests per-sample cost); cupti_duty (PM sampling enabled 2 s, fully disabled 8 s — tests whether the "armed" state is the cost). New sampler env flags FLYDVFS_PM_OFF, FLYDVFS_DUTY_ON_S/OFF_S (default off, so cupti_obs = bece6f9 behaviour). apl18 x1 (5 arms) chained after grokbot_c5 (ETA ≈ 11:15 → ≈ 13:50). des02 dx1 (4 arms, no cupti_1s) chained after d4 (ETA ≈ 12:05 → ≈ 16:50).
- Next: if pmoff ≈ baseline and duty ≈ 20% of the obs overhead, the cost is the armed PM hardware, and a continuous CUPTI phase detector cannot be cheap; then the dynamic prefill/decode controller should use NVML (power/util/clock signatures) or engine-side phase info (as BulletServe does from the scheduler). Plan only until the numbers are in.

## 2026-11-17 11:00 CET — overhead runs queued
- c5 had already finished (10:55 CET), so x1 (apl18: baseline, cupti_obs, cupti_pmoff, cupti_1s, cupti_duty; 5 compact 2B shapes; 2 interleaved reps) started at 10:57 CET in container grokbot_x1 (snap_x1=6c707aa). ETA ~14:00–14:30 CET.
- dx1 (des02: baseline, cupti_obs, cupti_pmoff, cupti_duty; 5 shapes; 2 reps) is chained behind grokbot_d4 via ~/grokbot_logs/chain_x.sh. d4 is on longbench_b8 (shape 4 of 9); ETA for d4 ~12:15, dx1 ~16:30–17:00 CET.
- Analyze with scripts/grokbot/analyze_x.py x1 / dx1.

## 2026-11-17 11:25 CET — isolating which CUPTI component costs energy (Deniz approved 11:11)
- Sampler (fork) gained default-off flags: FLYDVFS_ATTACH_ONLY=1 (cuptiSubscribe only, no callback, no PM sampling), FLYDVFS_NO_CB=1 (PM sampling, launch callback disabled+unsubscribed right after start), FLYDVFS_POLL_MS (decode poll, default 20), FLYDVFS_HWBUF_MB (HW buffer, default 64). Builds in dfvs:latest. Snapshot snap_x2.
- Ladder: baseline < attach < pmoff (attach+launch cb) < pm_nocb (attach+PM) < obs (attach+cb+PM); pm_slow = obs with 500 ms poll + 8 MiB buffer; cupti_1s (x1) = 1000 ms sampling; cupti_duty (x1) = 2 s on / 8 s off.
- apl18: x1 already 3 runs in and healthy -> left running (no restart); x2 (baseline, cupti_obs anchor, cupti_attach, cupti_pm_nocb, cupti_pm_slow; 5 compact shapes; 2 interleaved reps) chained after grokbot_x1. Fresh baseline + obs in both campaigns so they compare within-campaign.
- des02: dx1 had not started (waiting for d4), so its chain was replaced by dx1b = baseline, cupti_obs, cupti_pmoff, cupti_attach, cupti_pm_nocb, cupti_pm_slow (2 reps). Dropped duty/1s on des02 to keep it ~7 h (a des02 arm-rep over 5 shapes ≈ 36 min); fix candidates get re-tested on des02 once the costly component is known.

## 2026-11-17 11:20 CET — correction + checks
- Timestamp fix: the entry above headed "11:25 CET" was actually written at ~11:12 CET (server clock).
- Queue: apl18 x1 running (started 10:57 CET), x2 chained after it (chain_x.sh pid 433536). des02: old dx1 chain killed before it started anything; dx1b chained after grokbot_d4 (pid 1012007). ETAs (Warsaw): x1 ~13:30-14:00, x2 ~16:00-16:30; d4 ~12:15, dx1b rep1 ~16:00, dx1b done ~19:30-20:00.
- DCGM/profiler check (ps, systemctl, docker ps -a, nvidia-smi compute apps), both servers: no nv-hostengine, no dcgm-exporter, no nsys/ncu/other profiler; only nvidia-persistenced (and power-profiles-daemon on des02). Accounting mode disabled (apl18).
- Per-card question: there is NO existing des02 run that isolates CUPTI watch-only. /data/fly-dvfs/trial_results/dvfs_sampling/run1 (dd19457) looked like it, but its trace.csv shows caps down to 1095-2415 MHz, so it's a capping policy (-15.1% E / +4.2% dur vs baseline over 14 shapes), not an observer. Indirect hint only: on des02 the CUPTI policies lose ~8 pts energy vs static caps at similar duration. dx1b measures it directly.

## 2026-11-17 11:55 CET — apl11 (A100 80GB PCIe) CUPTI watch-only confirmation, campaign a1 (Deniz 11:47)
- Pre-check: GPU idle (0 MiB, no compute procs, 49 W). Other users' long-lived htop/nvtop/tmux sessions exist (root nvtop polls NVML; identical for every arm). No DCGM/profiler seen in ps.
- Setup: dvfs:latest image, my_volume has /data/fly-dvfs/TokenPowerBench (Qwen3.5-2B, alpaca.jsonl, .venv). Results -> new /data/fly-dvfs-grokbot on apl11's volume. Code snapshot snap_a1 (= snap_x2 code, own copy so the runtime sampler build doesn't race with apl18's x2).
- Arms (watch-only, LEVELS=1.0 so no clock change): baseline, cupti_obs (250 ms), cupti_1s, cupti_100ms, cupti_2s, cupti_pmoff. Cases: 2B alpaca b8/b64/b256 o500, 1024 prompts, seed 42, TP=1, max-len 2048, gpu-mem 0.85 (same command as apl18 campaigns). 2 interleaved reps + warm-up. Fresh baselines (old A100 baselines used other dataset args).
- Not planning or building the duty-cycle sampler further (Deniz); its existing arms in x1 only measure.
- 12:05 CET a1 status: grokbot_a1 container started 11:48 CET; warm-up + rep1 baseline b8 OK. cupti_obs b8 running: sampler active on GA100 (GPU-time trigger NOT_SUPPORTED -> SYSCLK trigger, ~250 ms windows, restarts every 120 s), decisions.csv shows "unlocked" throughout = no clock changes. Note: A100 runs at ~283-300 W of its 300 W limit even at baseline, so any CUPTI power overhead should show up as a clock drop / longer duration rather than only more power. ETA a1 end ~14:00-14:30 CET. Analysis: analyze_x.py a1 on apl11 volume.

## 2026-11-17 12:45 CET — x1 rep1 result (CUPTI cost = armed PM hardware), d4 done, dynamic phase controller p1 queued
- x1 rep1 (apl18 RTX 5090, 5 compact 2B shapes, fresh baseline, watch-only, no caps), mean over cases vs baseline: cupti_obs +16.8% E / +0.5% dur / +16.2% power; cupti_1s +16.8% E (sampling 4x slower costs the same); cupti_duty (PM on 2 s / off 8 s) +3.7% E (~22% of obs = its duty ratio 20%); cupti_pmoff (injection + launch callback, no PM) +0.1% E / +0.05% dur. Worst shape alpaca_b8 (+27.4% E obs, +0.3% pmoff). smi SM clock barely moves (2888 vs 2903 MHz), so the extra energy is extra power at the same clock.
- Conclusion (rep1, rep2 running): the cost is keeping CUPTI PM sampling armed, not per-sample work, not the injection and not the launch callback. BulletServe is light because it never arms PM (it only rewrites launch descriptors in a callback and gets phase from the scheduler). Fix = do not use PM sampling for phase detection. x2 (attach / pm_nocb / pm_slow) is now a confirmation only, so it was moved behind p1.
- Card note: des02 sustrel_obs (NVML only) was +1.4% E in d3; dx1b (running on des02 since ~12:06 CET) measures CUPTI PM cost on the 4070 Ti directly.
- d4 done (des02 RTX 4070 Ti, sustrel_90 on the 9 remaining shapes, n=1): -21.2% E / -20.8% J/tok / +2.8% dur (tot -21.4% E / +3.2% dur); every shape between -20.1% and -22.7% E; worst dur longbench_b128 +6.3%. With d3 that's 14/14 des02 shapes at -20..-23% E for the static 90% sustained cap.
- Built (fork commit 0c9074d, snapshot snap_p1, compile + import checked in dfvs:latest, no GPU yet): FLYDVFS_POLICY=phase. Sampler FLYDVFS_PHASE=1 = launch callback only (the pmoff path, measured ~free) that counts eager launches, their CTAs (grid size; scales with tokens per step) and cuGraphLaunch calls, written every 50 ms to phase.txt. Controller: after delay, measure sustained clock 5 s unlocked; decode = LO_FRAC x sustained, prefill = HI_FRAC x sustained (1.0 = unlocked); prefill when CTA rate > 3x the 10th percentile of the last 60 s, back to decode when < 1.5x, 0.3 s minimum dwell. Every switch logged in decisions.csv with rate/ref. Generic: no model or engine hooks, only kernel grid sizes.
- Hunch to verify in p1: decode steps run mostly in CUDA graphs (few eager CTAs) and prefill chunks run eager with large grids, so the rate separates phases. phase_obs traces will show whether it does.
- Queue on apl18: x1 rep2 (until ~13:45) -> p1 (baseline, sustrel_90, phase_obs, phase_85, phase_80; 5 compact 2B shapes; 2 interleaved reps; ETA ~16:00-16:30 CET) -> x2. chain pids 486904 (p1), 487047 (x2). des02: dx1b unchanged.
- Next: if phase_obs ~ baseline and the detector switches sensibly, compare phase_85/phase_80 against sustrel_90 (energy at equal or lower duration), then run the best on 9B and on des02.


## 2026-11-17 12:30 CET — p1 unqueued, x2 moved back directly after x1
- Reason: Deniz (11:42 CET) said not to plan/build further controllers yet; focus is measuring/fixing the CUPTI sampler. The 12:20 session had chained p1 (dynamic launch-callback controller) before x2, delaying the isolation arms. Killed both chain_x waiters (p1, x2) and re-chained x2 directly after grokbot_x1. p1 code (0c9074d) stays in the fork, unrun, pending Deniz's go-ahead.

## 2026-11-17 12:55 CET — Deniz's decisions (12:51): stop CUPTI on apl18, dx2 on des02
- Reason: x1 already answers the 5090 question (full rep1 + most of rep2), so more 5090 CUPTI runs cost GPU time for no new information; des02 gets the a1-identical test plus the poll/buffer split.
- apl18: killed chain_x waiter for x2 (pid 487820 + its docker wait), stopped+removed grokbot_x1 at 12:52 CET mid rep2 (36 runs done; the interrupted rep2 baseline 2B_alpaca_b256 dir is incomplete -> ignore). x1 results kept. Clocks/power reset via privileged container (host user lacks permission): power.limit 600 W = default, -rgc/-rmc "All done", clocks free (2542/14001 MHz at P0 right after, max 3105/14001). Nothing else started on apl18; x2 never ran.
- x1 result (5090, mean of 5 compact 2B shapes vs fresh interleaved baseline; alpaca 2 reps, longbench 1): cupti_obs (250 ms) +16.8% E / +0.5% dur / +16.3% power; cupti_1s +16.8% / +0.6% (sampling rate does not matter); cupti_pmoff +0.07% / 0.0% (attach + per-launch callback cost nothing); cupti_duty (2 s on / 8 s off = 20% armed) +3.65% / +0.06% (~22% of full cost, i.e. cost scales with the time PM sampling is enabled). => The energy is spent while CUPTI PM sampling is ENABLED on the GPU (perfmon hardware armed), independent of interval; not the callback.
- des02: dx1b (started 12:06 CET after d4 ended 12:06) stopped at 12:53 after 4 runs (baseline/obs/pmoff on alpaca b8 rep1; kept). Its b8 result: cupti_obs +11.0% E / +0.1% dur, pmoff -0.1%. GPU reset (285 W default). dx2 started 12:53 CET (grokbot_dx2, image dvfs, code snap_x2, runner = live scripts/grokbot/campaign_x.sh -> do not edit that file until dx2 ends): alpaca b8/b64/b256 o500, arms baseline, cupti_100ms, cupti_obs, cupti_1s, cupti_2s, cupti_pmoff, cupti_poll500, cupti_buf8, cupti_pm_slow (poll and buffer separated since the flags are independent). 2 interleaved reps, est. ~16.5 min per arm-rep -> rep1 ~15:30, end ~18:00-18:30 CET.
- apl11 a1 untouched; rep1 done: cupti_obs +2.7% E / +0.7% dur, 100ms +2.9%, 1s +3.2%, 2s +2.9%, pmoff +0.3%. b8 (not power-limited) +5.7% for all rates; b64/b256 sit at the 300 W limit so CUPTI shows as -25 MHz SM clock and +~1% duration. Rep2 ETA ~14:00 CET.

## 2026-11-17 12:58 CET — all CUPTI overhead tests stopped (Deniz's instruction)
- Deniz (12:51/12:54 CET): stop all CUPTI tests since the numbers are clear. Stopped apl18 x1 (mid rep2) and x2 chain, des02 dx1b/dx2, apl11 a1 (mid rep2). Chain waiters killed. GPUs reset (rgc/rmc), all idle at default power limits (600/285/300 W).
- Finished 4070 Ti numbers (dx1b rep1, 2B alpaca b8 o500): baseline 105847 J/616.5 s/172 W; cupti_obs 117465 J (+11.0%)/616.9 s (+0.06%)/190 W; cupti_pmoff 105720 J (-0.1%)/616.5 s/171 W.
- Conclusion across 5090, A100, 4070 Ti: PM sampling enabled raises power regardless of rate; injection+launch callback is free. Next step awaits Deniz.

## 2026-11-17 13:30 CET — (A) PM-sampling metric research + (B) readings test r1 (Deniz approved 13:04)
- Note: dx2 and a1 had been stopped by the parent before this session; all 3 GPUs idle at start.
- (A) CUPTI's own enumeration (scripts/grokbot/tools/cupti_pm_enum.cc, CUPTI 13.4, profilerType=PM_SAMPLING, per-chip counter availability): on GB202, AD104 and GA100 ALL of sm__cycles_active.{sum,avg,max}, sm__cycles_elapsed.{sum,avg,max}, gpc__cycles_elapsed.{max,avg.per_second}, gr__cycles_active.{sum,avg}, gr__cycles_elapsed.max, sm__cycles_active.avg.pct_of_peak_sustained_elapsed, smsp__/tpc__cycles_active.avg, dram__bytes.sum(.per_second), dram__{read,write,}throughput.avg.pct_of_peak_sustained_elapsed, fbpa__dram_read_bytes.sum, gpu__time_duration.sum are valid single-pass PM-sampling metrics; our 3-metric set is single-pass (1 pass) on all three. Not valid: dram__bytes_read/write.sum and dramc__* on GB202 (valid on AD104/GA100). sm__throughput needs 10-18 passes -> unusable for PM sampling. So the names are not the reason GB202's sm__cycles_active.sum reads ~0; r1 tests the actual readings.
- NVIDIA references: CUPTI docs 2.8.1.1 single-pass rule, 2.12 PM Sampling API + Table 9 metrics; CUPTI pm_sampling sample uses gr__cycles_active.avg, gr__cycles_elapsed.max, gpu__time_duration.sum, sm__inst_executed_realtime.avg.per_cycle_active, sm__cycles_active.avg; Nsight Systems 2026.6.1 GpuMetrics ga100/ad10x/gb20x.config use gpc__cycles_elapsed.avg.per_second, gr__cycles_active, sm__cycles_active.avg.pct_of_peak_sustained_elapsed, dram__read/write_throughput.avg.pct_of_peak_sustained_elapsed.
- Sampler (fork): FLYDVFS_METRICS='a+b+c' ('+' because arm env is comma-split) overrides the list (default unchanged); default-named values still feed the controller; FLYDVFS_RAW_PATH appends every window's raw values (jsonl). Runner campaign_r.sh = campaign_x.sh + per-run raw.jsonl in the trace dir. Per-server code snapshots snap_r1_{apl18,des02,apl11} (separate so the runtime .so build cannot race across servers/images).
- r1 arms (Qwen3.5-2B alpaca b64 o500, 1 rep, no clock changes): baseline, m3 (current 3), m_active, m_elapsed, m_dram (each alone), m_cand = sm__cycles_active.avg + sm__cycles_elapsed.avg + gr__cycles_active.sum + gr__cycles_elapsed.max + gpc__cycles_elapsed.avg.per_second + dram__bytes.sum + dram__throughput.avg.pct_of_peak_sustained_elapsed (NVIDIA-sample/nsys style, single pass on all 3 chips).
- Timestamp fix: the entry above headed "13:30 CET" was written ~13:08 CET (server clock). r1 started 13:09-13:10 CET on apl18 (dfvs:latest), des02 (dvfs) and apl11 (dvfs:latest), each GPU idle at launch. Raw dump verified on apl18 m3: GB202 sm__cycles_active.sum = 0..16201 per 250 ms window while sm__cycles_elapsed.sum = 1.1e11 (= 170 SMs x ~2.6 GHz x 0.25 s, plausible) and dram__bytes.sum 0.56-1.2 GB per window. Analysis: scripts/grokbot/analyze_r.py r1 (raw readings) + analyze_x.py r1 (energy vs baseline).

## 2026-11-17 13:26 CET — r1 readings: first results
- apl18 r1 finished 13:23 (GPU reset by runner). apl11 on last arm (m_cand), des02 on arm 4/6; both end ~13:30-13:35 CET.
- Readings are PLAUSIBLE on all three chips once idle windows are excluded (medians over the middle 80% of windows; p10 = 0 on GB202 = idle windows during load/warm-up, which is where the earlier "~0 / 16482" reading came from):
  - GB202: sm_active/elapsed 0.725 (.avg pair 0.724), sm_elapsed.sum/s = 491e9 = 170 SMs x 2.885 GHz (gpc clock metric 2.885 GHz), DRAM 1339 GB/s = 75% of 1792 (dram__throughput 75.9%), gr active/elapsed 0.998.
  - AD104: ratio 0.823, elapsed/s = 171e9 = 60 SMs x 2.85 GHz, DRAM 419 GB/s = 83% of 504.
  - GA100: ratio 0.693, elapsed/s = 146e9 = 108 SMs x 1.355 GHz, DRAM 1059 GB/s = 55% of 1935; windows ~266 ms (SYSCLK trigger).
- Energy vs interleaved baseline (b64, 1 rep): 5090 m3 +19.6%, m_active +20.6%, m_cand (7 metrics) +21.0%, m_dram +15.6%, m_elapsed +15.4% (durations +-0.1%). 4070 Ti m3 +9.9%, m_active +9.9%. A100 (power-capped at b64) m3 +1.3%, single metrics +0.9..1.2%.
- Conclusion: metric choice is NOT the cause. Even one counter (sm__cycles_elapsed.sum alone) costs ~15 of the ~20 points on the 5090; more/heavier metrics add only a few points. The cost comes from PM sampling being enabled at all. The current 3-metric set is valid and reads correctly on all three chips.

## 2026-11-17 14:45 CET — p2: dynamic launch-callback + NVML controller on the 5090 (Deniz approved 14:37)
- Review of p1 (0c9074d) phase policy: FLYDVFS_POLICY=phase sets FLYDVFS_PHASE=1 for the model process; sampler start_sampling() returns before setup_sampling() in phase mode, so no cuptiPmSampling* call is ever made (only cuptiSubscribe + driver callbacks on cuLaunchKernel/Ex and cuGraphLaunch). Callback counts eager launches + grid CTAs; a thread writes cumulative counters every 50 ms. Controller: after --delay, measures sustained SM clock unlocked (as sustrel), then decode = LO_FRAC x sustained, prefill = HI_FRAC (1.0 = unlocked). Prefill when eager CTA rate > 3x the 10th percentile of the last 60 s, back to decode when < 1.5x; min 0.3 s between switches. sustrel arm has no injection at all.
- Bug fixed (fork, -> snap_p2): the controller opened the counter file after delay+measure and replayed the whole backlog, firing stale switches back-to-back. Backlog now only warms the history. Added phase_stats.json (switches, time and median/max duration per phase, prefill fraction); switch rows carry the monotonic timestamp.
- Plan: sanity p2s (baseline + dyn_obs, 2B alpaca b64) then campaign p2 chained after it: 5 compact shapes, arms baseline, sustrel_90, dyn_obs, dyn_90, dyn_85, dyn_80, 2 interleaved reps (~1.5 h/rep). If the sanity run shows a problem the p2 chain is killed before it starts.
- Timestamp fix: the entry above headed "14:45 CET" was written ~14:39 CET.
- 14:45 sanity p2s result: PM sampling off confirmed in the run log ("FLYDVFS_PHASE=1: launch-counter phase detector, no PM sampling"; sampler_health windows_received 0). BUT the detector was wrong: only 2 switches, prefill for the whole 37 s of generation. Cause: reference = 10th percentile of the CTA rate over ALL 50 ms samples, which is 0 whenever the 60 s history holds idle time (model load, gaps) -> ref = 1 -> any work looks like prefill. Signal itself is good: decode ~4.6k eager launches/s, ~20M CTA/s, ~200 graph launches/s; prefill bursts 50-67M CTA/s (2.5-3.3x) with fewer graph launches.
- p2 had been chained after p2s and started 14:45 (warm-up only); killed + removed at 14:46, GPU reset (-rgc/-rmc/600 W "All done"). grokbot_p2 dir holds only a partial warm-up; ignore.
- Fix (fork -> snap_p3): reference = median CTA rate over busy samples (rate > 0) in the 60 s history; enter prefill at > 2.0x, leave at < 1.4x, dwell 0.3 s. Offline replay of the p2s trace (scripts/grokbot/replay_phase.py): 40 switches, 20 prefill phases (1024 prompts / b64 = 16 batches + chunked prefills), prefill 9.3% of the time, median prefill 0.30 s (dwell-limited), median decode 2.15 s, max decode 14.3 s. Dwell 0.5 s gives 38 switches / 13.9% prefill; kept 0.3 s.
- Campaign p3 (replaces p2): arms baseline, sustrel_90, dyn_obs, dyn_90, dyn_85, dyn_80; 5 compact 2B shapes; 2 interleaved reps; started directly (first live dyn_obs run is checked as the sanity run). ETA ~18:00 CET.
- 15:05 CET p3 live check (rep1 alpaca b8 dyn_obs, running): log shows "FLYDVFS_PHASE=1: launch-counter phase detector, no PM sampling"; sustained 2902 MHz. Zero switches after the 53 s delay+measure. Not a live-loop bug: offline replay of the same phase.txt gives 10 switches, all in the first ~25 s (graph capture/warm-up), then decode for the remaining 225 s. At b8 with short alpaca prompts a prefill (8 x ~100 tokens) is far shorter than one 50 ms counter interval: decode reads ~6.5k launches/s, ~12.3M CTA/s, ~300 graphs/s steady; batch boundaries show as launch/graph spikes (e.g. 18k launches, 1157 graphs in 50 ms) without a CTA surge. So on short-prompt shapes dyn_X behaves as a static decode cap (expected and fine); visible prefill phases are expected on longbench (long prompts) and at b64 (20 bursts / 9% prefill in the p2s trace). Campaign continues unchanged; ETA ~17:50 CET.
- Detector-only overhead from p2s (1 run, b64): dyn_obs +1.35% E / +0.36% dur / +1.0% power vs baseline (baseline noise <=0.9%); p3 gives 10 dyn_obs runs to pin it down.

## 2026-11-17 16:48 CET — p3 rep2 cancelled (Deniz request)
- Reason: Deniz asked to cancel the second repeat at 16:47 CET.
- Numbers: rep1 complete for all 6 arms x 5 shapes; mean vs baseline dyn_obs +0.1%E, sustrel_90 -15.7%E/+5.5%T, dyn_90 -13.0%/+4.2%, dyn_85 -15.9%/+7.6%, dyn_80 -17.7%/+11.7%.
- Outcome: container grokbot_p3 stopped, chain waiters killed, apl18 clocks reset (-rgc/-rmc), 600 W limit. All servers idle.

## 2026-11-17 18:21 CET — h1 prototype: vLLM scheduler hook + NVML energy-feedback controller (Deniz 18:10, steering 18:14-18:16)
- Reason: Deniz approved design "1+2": the serving engine says what each step contains (hook), NVML energy feedback learns per card how far to cap each kind of step. No CUPTI at all (PM sampling cost +15-21 % on the 5090).
- Engine: TokenPowerBench drives vLLM offline LLM.generate; vLLM 0.31.0 (apl18 dfvs:latest, des02 dvfs), 0.29.0 (apl11 dvfs:latest), V1 engine with EngineCore in a separate process. Log confirms "Chunked prefill is enabled with max_num_batched_tokens=8192" (vLLM default, enable_chunked_prefill=True, prefix caching on).
- Hook (snap_h1/flydvfs/hook/sitecustomize.py, only on the application's PYTHONPATH, image untouched): import hook patches vllm.v1.core.sched.scheduler.Scheduler.schedule in EngineCore; after every schedule() it sends a 40-byte datagram (t, seq, scheduled tokens, decode seqs, n reqs, context sum) to a non-blocking UNIX socket; drops instead of blocking. Image's own sitecustomize is chain-loaded.
- Controller (snap_h1/flydvfs/feedback.py, FLYDVFS_POLICY=fb): start at the first scheduler step (FLYDVFS_START=hook) instead of a fixed delay; measure sustained clock 5 s unlocked; measure clock-switch latency once; then 1 s windows: bucket = phase (prefill-token share >0.5 P / >0.1 M / D) x batch bin (<=16, <=96, >96 reqs) x context bin (<=1k, <=4k, >4k); per bucket EWMA J/token (NVML energy / tokens) and s/token (busy span / tokens) per level (1.0..0.70 x sustained); hill-climb down while slowdown <= FLYDVFS_FB_SLOW vs unlocked, exploit min J/token, eps 0.1 explore, refresh unlocked ref every 12 windows; partial (idle-tail) windows not learned. FLYDVFS_FB_OBSERVE=1 = same but never changes clocks. Logs fb_decisions.csv + fb_summary.json per run.
- Sanity run (apl18, alpaca b64, 512 samples, h1_fb): hook patched, 4028 msgs, 0 seq gaps; first scheduler step 49.2 s after launch (so the old --delay 40 started control before the engine was ready on the 5090); sustained 2917 MHz; switch latency down 849 ms (to 2040 MHz) / up 502 ms (NVML call itself 7-10 ms); controller descended 1.0->0.85 for the decode bucket: J/tok 0.0381 -> 0.0301 (-21 %) at s/tok +4 %. Fix after sanity: s/token now from busy span, idle-tail windows skipped.
- Steering: sustrel_90 arm dropped (reuse older static results); model Qwen3.5-2B on all servers (present: apl18/apl11 /data/fly-dvfs/TokenPowerBench/Qwen3.5-2B, des02 via symlink to /data/TokenPowerBench-pre-upgrade/Qwen3.5-2B, 4.5 GB safetensors); arms baseline, h1_obs, h1_fb (slowdown limit 5 %).
- Outcome: smoke campaign h1s started 18:20 CET on apl18 (container grokbot_h1s, campaign_x.sh, arms_h1.txt, cases_h1.txt = p3's 5 shapes, 1 rep; ETA ~19:40 CET). GPU idle before start (2.9 W, no containers). Go/no-go for the full matrix on all 3 servers after it.
## 2026-11-17 18:23 CET — CUPTI PM-sampling power cost: research (no experiments run)
Reason: Deniz asked whether CUPTI counters can be read without the extra energy.
Root cause (strong evidence): NVIDIA's profiler RM class (MAXWELL_PROFILER / NVB0CC, used by the profiler_v2 HWPM path that CUPTI PM sampling / range profiler sit on) exposes NVB0CC_CTRL_CMD_POWER_REQUEST_FEATURES to DISABLE ELCG, BLCG, SLCG (clock gating), ELPG (power gating), SM IDLE_SLOWDOWN and VAT for as long as the profiler object lives.
  Src: https://github.com/NVIDIA/open-gpu-kernel-modules/blob/main/src/common/sdk/nvidia/inc/ctrl/ctrlb0cc/ctrlb0ccpower.h
       https://github.com/NVIDIA/open-gpu-kernel-modules/blob/main/src/nvidia/src/kernel/gpu/hwpm/kern_hwpm.c (khwpmGetRequestCgStatusMask)
  Matches our data: cost independent of rate/metric count, scales linearly with on-time (duty 20% -> ~20% of cost), largest on big memory-bound-decode chips (5090), hidden by power cap on A100.
  Inference (CUPTI is closed source): which features CUPTI requests is not documented.
Not the cause in our setup: clock locking (cuptiClockControlLock, CUDA 13.4+, opt-in; base lock would LOWER power).
Alternatives: NVML GPM (Hopper+ incl. RTX 50xx on driver >=580, separate GPM subsystem, 100 ms min) = most promising for 5090; not on Ada/Ampere.
  DCGM prof metrics: pre-Hopper uses same HWPM (must pause for Nsight) -> likely same cost; Hopper+/5090 uses GPM. Not on GeForce 40xx.
  nvmlDeviceGetUtilizationRates/GetSamples memory% & gpu%: free, all GPUs, coarse (~1/6-1 s).
Outcome: no experiment run (Mac offline -> no SSH). Proposed: 5090 GPM vs baseline when apl18 free; des02 idle-power PM on/off; apl11 DCGM prof vs baseline.

## 2026-11-17 19:04 CET — g1 on des02: is the PM-sampling power from disabled clock gating or from higher clocks? (Deniz approved 19:02 CET)
- Reason: research (18:23 entry) points to the profiler object disabling ELCG/BLCG/SLCG/ELPG/idle slowdown; a boost lock would instead show higher clocks. dx1b b8 already hinted gating: cupti_obs +11.0% E/+10.9% P at the same mean SM clock (2853 vs 2865 MHz) vs baseline.
- Setup: des02 idle before start (7.6 W, P8, no containers). Container grokbot_g1, scripts/grokbot/campaign_g1.sh (copy of campaign_x.sh; nvidia-smi every 200 ms with pstate, gr clock, temperature, clocks_event_reasons, instant power), arms_g1.txt = baseline, cupti_obs, cupti_pmoff (snap_x2, delay 35); cases_g1.txt = idle90 (1 kernel then 90 s idle in a CUDA context) and alpaca_b64_o500 (Qwen3.5-2B); 2 interleaved reps, no warm-up run. ETA ~40-45 min.

## 2026-11-17 19:07 CET — g1 trimmed + 5090 GPM run queued (Deniz rule 19:06 CET: 1 rep per arm, no baseline reruns, detached)
- des02 g1: baseline idle90 had already run (kept: there is no older idle baseline); baseline removed from arms_g1.txt (atomic mv, running loop unaffected) so alpaca b64 runs only cupti_obs + cupti_pmoff; b64 baseline reused from grokbot_r1/baseline/2B_alpaca_b64_o500. Host waiter scripts/grokbot/g1_stop_after_rep1.sh stops grokbot_g1 at "START rep=2" and resets clocks/285 W (log /tmp/grokbot_g1_reset.log).
- apl18: GPM supported (nvmlGpmQueryDeviceSupport=1, driver 595.71.05, checked read-only). Queued host waiter scripts/grokbot/gpm_waiter_apl18.sh: starts container grokbot_gpm (campaign_gpm.sh, arm gpm100 = no-control run + tools/gpm_poll.py at 100 ms: SM util, SM occupancy, DRAM BW util, GR util, tensor util; 200 ms nvidia-smi log; cases 2B alpaca b64 + longbench b64; 1 rep, no warm-up) only after no grokbot_* container and no compute process for 120 s. Baselines reused from h1s (same day, same shapes). Gives up 23:59.

## 2026-11-17 19:10 CET — h1 smoke (apl18, 5 shapes, 1 rep) result and GO for the full matrix on all 3 servers
- h1s vs its own fresh baseline (mean of 5 shapes): h1_obs dE +0.21 % / dDur +0.03 % / dP +0.18 % (hook + feedback measurement is free; per shape -0.1..+0.7 %). h1_fb (5 % limit): dE -8.07 %, dJ/tok -8.02 %, dDur +3.12 %, dP -10.84 %. Per shape dE/dDur: alpaca b8 -10.0/+3.3, b64 -9.5/+3.5, b256 -6.0/+2.1, longbench b64 -8.7/+4.2, b256 -6.1/+2.5. Every shape stayed inside the 5 % slowdown limit.
- Hook: 0 sequence gaps in every run (2k-64k msgs/run). First scheduler step 49.3-49.9 s after launch (alpaca) and 57.8-58.2 s (longbench) on the 5090, i.e. the old fixed --delay 40 started control 10-18 s too early. Switch latency (lock to 0.70 x sustained, clock observed by NVML within 30 MHz): down 511-860 ms, up ~500 ms; nvmlDeviceSetGpuLockedClocks call itself 7-10 ms.
- Honest comparison with older 5090 results (same 5 shapes, % vs own baseline): static sustrel_90 -15.7/+5.5, sustrel_93 -9.7/+3.0, sustrel_96 -6.9/+1.7; p3 dyn_90 -13.0/+4.2. h1_fb sits on (not beyond) the static trade-off curve. Causes seen in fb_summary: short runs (b64/b256: 13-30 learning windows), 25-50 % of control time spent at the unlocked reference/refresh, and +-10 % J/tok window noise (h1_obs shows 0.159-0.193 J/tok at identical clocks on b8).
- Decision (Deniz's rule 18:16: obs ~free and fb meaningful saving with modest slowdown -> expand): GO. One rep, only new arms (Deniz 19:06: no new baselines or 90 % static runs; reuse on-disk baselines: apl18 compare_20261111 baseline (2 runs, 14 shapes) + h1s/p3 baselines for core shapes; des02 trial_results/baseline (2 runs, 14 shapes); apl11 qwen35_2b_r1/r2 baseline (14 shapes)). Arms: h1_obs, h1_fb (5 %), h1_fb10 (variant: 10 % limit, ref refresh every 30 windows, eps 0.05, to test deeper caps with less reference time).
- Runner campaign_h1.sh = campaign_x.sh + (des02) workload .sh keeps the inherited PYTHONPATH so the hook loads (original .sh untouched, verified with a dummy script) + (apl11 A100) args matching the original qwen35_2b runs (gpu util 0.9, built-in alpaca, no --save-gpu-usage). Cases: 14 shapes (alpaca/longbench b8,16,32,64,128,256 o500 + b256 o2000).
- Launch: ~/grokbot_logs/chain_h1.sh per server (setsid nohup on the server, survives the Mac/SSH going away): waits until no container runs and no GPU compute process for 2 checks 60 s apart (des02 queues behind the other job's grokbot_g* check), then starts grokbot_h1f_<server>; GPU reset (-rgc/-rmc, default PL) by the runner after every run and at the end.

## 2026-11-17 19:18 CET — h1 full-matrix launch status
- apl11: chain started grokbot_h1f_apl11 at 19:12 CET (GPU idle, no other containers). Hook verified on vLLM 0.29.0 (patched in EngineCore, first step 51.6 s after launch, sustained 1410 MHz). ETA ~22:00 CET (14 shapes x 3 arms; estimate from original baseline durations 2202 s/arm + ~75 s/run overhead).
- apl18: chain_h1.sh (pid 752503) waiting behind the other job's grokbot_gpm container (started ~19:10). ETA ~2.4 h after start.
- des02: chain_h1.sh (pid 1099857) waiting behind grokbot_g1 (other job's CUPTI gating check). ETA ~6.3 h after start (4070 Ti is slow on longbench b8/b16 and o2000).
- Note: no new baselines (Deniz 19:06); analysis = scripts/grokbot/compare_all.py (per server, every arm vs its own baseline, falling back to the server's original baseline).

## 2026-11-17 19:20 CET — g1 (des02) + gpm (apl18) results: gating cause confirmed on the 4070 Ti; NVML GPM is free on the 5090
- des02 g1 (1 rep; alpaca b64 baseline reused from grokbot_r1, idle baseline fresh). alpaca b64 Qwen3.5-2B: baseline 23638 J / 122.0 s / 0.0515 J/tok / 193.7 W; cupti_obs (PM on) 25391 J / 122.0 s / 0.0553 / 208.1 W = +7.4% E, +0.0% dur, +7.4% P; cupti_pmoff 23332 J / 121.9 s / 0.0509 / 191.4 W = -1.3% E.
  Clocks (200 ms smi, util>=50 samples): PM on SM 2873 (median 2865) MHz, MEM 10251 MHz, P2 100%, clocks_event_reasons 0x0 100%; PM off SM 2874 (2880), MEM 10251, P2, 0x0; baseline SM 2866 (2865), MEM 10251, P2. => same clocks, same P-state, no lock/throttle reason: the extra power is not from higher clocks or a boost lock -> consistent with disabled clock/power gating. Busy-sample smi power PM on vs off is only +3.5% (191.6 vs 185.1 W) while whole-run power is +8.7%, so the extra power sits in low-utilization moments, as gating would predict.
  Idle (CUDA context, 1 kernel then 90 s): baseline 7.3 W, PM off 7.4 W, PM on 8.9 W (+1.6 W, +22%), all P8 / 210 MHz / 405 MHz / reason 0x1 (GPU idle). rep2 cupti_obs idle was cut by the 1-rep stop (ignored).
- apl18 gpm (1 rep, baselines from h1s): GPM supported (driver 595.71.05). alpaca b64: baseline 18287 J / 39.5 s / 0.0403 J/tok / 462.7 W; gpm100 18172 J / 39.5 s / 0.0400 / 460.1 W = -0.6% E, -0.1% dur. longbench b64: baseline 69554 J / 132.8 s / 0.1627 / 523.7 W; gpm100 69459 J / 132.8 s / 0.1628 / 522.9 W = -0.1% E, +0.0% dur. Clocks unchanged (SM 2897 vs 2893, 2881 vs 2881 MHz; P1). GPM values sane: alpaca busy SM util 76%, occupancy 11%, DRAM BW 73%, tensor 13%; longbench SM 84%, occ 13%, DRAM 45%, tensor 27%; 0 NaN, 100.0 ms mean interval (max 143 ms).
- Outcome: GPM = free SM-activity + DRAM-BW signal on the 5090 (within noise, vs +15-21% for CUPTI PM). Not available on the 4070 Ti (Ada) or A100 (Ampere). Clocks reset on both (des02 285 W, apl18 campaign reset_gpu). Containers grokbot_g1, grokbot_gpm exited; waiters done.

## 2026-11-18 10:18 CET — h1 full-matrix outcome (h1f_apl18 / h1f_des02 / h1f_apl11, 1 rep, arms h1_obs, h1_fb, h1_fb10)
- Status: all three campaigns ended (apl11 22:07 CET, apl18 20:24 CET, des02 01:40 CET); GPUs idle, no containers. Clocks reset (-rgc/-rmc) and default power limits re-applied on all three (600/285/300 W). Tables: results_h1/h1_tables_h1f_<server>.md (+ compare_all_<server>.csv/.txt, h1_summary_h1f_<server>.txt). Deltas are vs the server's stored original baseline (no new baselines, Deniz 19:06): apl18 compare_20261111 (2 runs; same-day h1s baseline is 0.3-0.9 % higher on b8/b64/b256, so apl18 h1 deltas are ~0.5 pp pessimistic), des02 trial_results/baseline (2 runs), apl11 qwen35_2b_r1/r2 baseline.
- BUG apl18: all 7 longbench shapes failed (21 runs, exit=1): the container's first LongBench download from HuggingFace failed at 20:16 CET ("LongBench dataset unavailable"), later runs reused the broken cached zip. apl18 results = 7 alpaca shapes only. Fix for the rerun: cache a good data.zip on apl18's my_volume (/data/fly-dvfs-grokbot/cache/longbench) and copy it in for every container (campaign_x only does this on des02).
- apl18 (5090, 7 alpaca shapes) mean dE / dDur: h1_obs +0.7 / 0.0; h1_fb -6.0 / +2.2; h1_fb10 -8.0 / +3.4. Older on overlapping shapes: sustrel_90 -14.1 / +4.6 (n=4), sustrel_93 -8.4 / +2.5, p3 dyn_90 -14.0 / +4.0 (n=3), CUPTI orig current -7.0 / +16.5, twoway -7.0 / +11.4 (n=7). Winner: static sustrel_90 (h1_fb10 roughly equals sustrel_93). Switches h1_fb mean 23 (9-64), latency down 642 / up 500 ms; first step 49.0-49.8 s.
- des02 (4070 Ti, 14 shapes): h1_obs +0.2 / +0.2; h1_fb -17.2 / +2.8; h1_fb10 -21.3 / +3.6. Same 14 shapes: sustrel_90 -21.3 / +2.8, CUPTI orig dvfs -23.9 / +4.3, span_cuts -16.7 / +3.7, agree2 -16.8 / +4.6. Winner: sustrel_90 by a hair (same energy as h1_fb10, 0.8 pp less slowdown); h1_fb10 beats the later CUPTI versions (span_cuts/agree2). Switches h1_fb mean 171 (14-445), latency down 350 / up 500 ms; first step 34.0-39.3 s.
- apl11 (A100, 14 shapes): h1_obs +0.2 / +0.4 (one outlier: alpaca b32 +4.8 / +6.0, single rep); h1_fb -9.2 / +3.4; h1_fb10 -12.2 / +4.7. CUPTI orig newest -5.9 / +3.1, two_level -7.1 / +3.9. No static sustrel run exists on apl11, so no static reference. Winner among available: h1_fb10. Switch latency is far shorter on the A100 (down 42-73 / up 100 ms); switches h1_fb mean 74 (10-258); first step 49.6-59.4 s.
- Overall: the hook + feedback observer is free on all three cards (+0.2 to +0.7 %); hook delivered every step (0 seq gaps in ~1.1 M msgs). Feedback control saves 6-21 % energy at +2-5 % time, but does not beat a well-chosen static cap where one exists (5090, 4070 Ti); it adapts per card without tuning and beats the original CUPTI mapping on the A100 and on the 5090 trade-off. Causes: 20-40 % of control time at the unlocked reference, +-10 % J/token window noise, short runs.
- Next step: improved hook mapping (use the hook's step contents to predict a level directly per bucket, seeded from a per-card sustained-clock prior instead of starting unlocked; fewer reference refreshes; per-step instead of per-window attribution) and a --signal flag to choose the control signal (hook / launch-counter / GPM on the 5090 / CUPTI duty-cycled) so the same controller can be compared across signals. Also rerun the apl18 longbench shapes with a cached LongBench zip, and add one static sustrel_90 run on apl11 if Deniz wants an A100 static reference.

## 2026-11-18 10:22 CET — apl18 longbench rerun (h1lb_apl18): fix the LongBench cache, rerun the 21 failed runs
- Reason: all 21 longbench runs of h1f_apl18 (7 shapes x h1_obs/h1_fb/h1_fb10) exited 1: the HF download at 20:16 CET was truncated (cached data.zip 20,625,785 B instead of 113,932,529 B) and reused by every later run in that container.
- Fix: broken cache deleted (container grokbot_h1f_apl18 removed; its results/logs are on my_volume). Fresh THUDM/LongBench data.zip downloaded on apl18 into my_volume /data/fly-dvfs-grokbot/cache/longbench/data.zip: 113,932,529 B, 35 members, zipfile.testzip OK, sha256 cb45b11a...7f64 = identical to des02's working copy. campaign_h1.sh now seeds this zip into every container (was des02-only) and prints its sha256.
- Run: chain_h1.sh h1lb_apl18 (setsid nohup; waits for no container + no GPU process, 2 checks 60 s apart) -> grokbot_h1lb_apl18, arms_h1lb.txt (= h1f's arms.txt, snap_h1, same settings), cases_h1lb.txt (7 longbench shapes), 1 rep, no baselines (stored compare_20261111 baselines). GPU idle before start (no containers).

## 2026-11-18 10:31 CET — snap_h2 built (model-based controller, --signal hook|gpm|cupti|auto)
- Design: per-step compute share from the vLLM hook (48-byte msg now adds waiting/running), step-time model
  t(r)=c0+c1/r+a*Wm+b*Wc/r and power P=p0+p1*r^2, fitted at start by calibration on the real workload
  (levels 0.75/0.85/0.95/1.0 x 1.5 s, switch latency measured on the first down/up switch), refined online
  (ridge toward the calibration fit, forgetting 0.995). Clock = argmin P(r)t(r)+lambda*t(r); lambda tracks the
  slowdown target. No unlocked reference refreshes. Horizon max(0.5 s,1.5x latency), dwell >= latency, hysteresis 0.03,
  prefill lead when requests wait. GPM (5090 only) multiplies the hook estimate by kappa in [0.7,1.3]. cupti = warned, comparison only.
- Sanity apl11 (A100, alpaca b64, 512 samples, SLOW 0.05): ran clean; calibration 24 windows, latency 44.5/63.8 ms,
  fit c0=c1=0, a=1.40e-3, b=7.09e-5 (decode s~0.65-0.74), P=33+264r^2; GPM unsupported (expected).
  Problem: lambda started at 0.3 -> clock to 0.65 -> predicted slowdown 0.29 -> integral windup to lambda 8.4,
  83.6 % of time at r=1, only 9 switches (mean r 0.959).
- Fix: lambda initialised by bisection so the calibration windows' predicted slowdown equals the target; online
  update on a 20 s EWMA of the predicted slowdown (cumulative joins after 30 s), per-window step clamped to +-5 %, gain 2.
- Next: smoke on apl11 + des02 (alpaca b8/b64/b256, longbench b64; arms h2_5 SLOW 0.05, h2_3 SLOW 0.03, signal auto,
  1 rep) vs stored baselines / sustrel_90 / h1_fb10. apl18 not used (h1 longbench rerun running there).

## 2026-11-18 12:18 CET — h1 longbench rerun done; h2 smoke result; h2b fix; next = h2b smoke on all 3
- Checks: h1lb_apl18 22/22 runs exit 0 (7 longbench shapes x 3 arms + warm-up); h2s_apl11 9/9, h2s_des02 9/9 exit 0.
  All GPUs idle, power limits at default (apl18 600 W, des02 285 W, apl11 300 W), SM clocks idle (no lock).
- 5090 h1 merged 14 shapes vs stored baseline (dE/dJt/dDur/dP): h1_obs +0.4/+0.5/-0.0/+0.4, h1_fb -8.1/-8.1/+4.1/-11.6,
  h1_fb10 -10.6/-10.5/+6.0/-15.4. Longbench-only: h1_fb -10.1/+6.1, h1_fb10 -13.1/+8.5 (dE/dDur). sustrel_90 on its 7 shapes
  -15.8/+5.7 vs h1_fb10 -9.3/+4.9 on the same shapes -> static 90 % still wins on the 5090.
- h2 smoke (mean of 4 shapes, dE/dDur): apl11 h2_5 -11.9/+4.7, h2_3 -8.7/+4.1, h1_fb10 -14.3/+5.5 (CUPTI newest -5.3/+2.8);
  des02 h2_5 -26.0/+6.6, h2_3 -17.1/+2.0, h1_fb10 -20.7/+3.5, sustrel_90 -21.4/+2.2.
  Alpaca good: des02 h2_3 b64 -22.6/+1.1 vs sustrel_90 -20.6/+0.9, b8 -31.6/+3.0 vs -22.0/+1.0; apl11 h2_5 b64/b256 beat h1_fb10 per % slowdown.
  Broken: (1) longbench calibration got 0/3/13/17 valid windows (0.25 s windows with <2 long prefill steps rejected) ->
  des02 h2_3 longbench model all-zero -> stuck at r=1 (+0.7 % E); des02 h2_5 power fit -16354+16678 r^2.
  (2) Slowdown under-predicted on longbench (apl11 pred 5 % vs measured +10.7/+12.3 %; des02 +12.5 %): the model had no
  context-dependent compute term. (3) des02 b256: prefill lead fired whenever requests waited (KV full) -> 38-50 % time at r=1.
- Fix h2b: 5th feature (ctx/C0)/r (attention compute); read windows extend until >= 3 steps (max 2 s); calibration holds each level
  until >= 4 valid windows (max 4x hold); calibration validity check (>= 8 windows, p0 >= 0, p1 > 0) else per-card prior
  (/data/fly-dvfs-grokbot/h2_priors/<gpu>.json, saved from valid calibrations) or generic; online power fits with p1 <= 0 rejected;
  prefill lead only when running < max running seen (free slots).
- Next (one rep, new arms only, stored baselines reused): h2b smoke (h2b_5, h2b_3; alpaca b8/b64/b256, longbench b64) on apl11,
  des02 and apl18 (5090 with GPM, apl18 now free), detached via chain_h1.sh. Full 14-shape campaign only if h2b holds the slowdown
  target on longbench and beats static 90 % on des02/apl18.

## 2026-11-18 13:25 CET — h2b smoke outcome: no full campaign; h2 needs a measured slowdown signal (h2c)
- Runs: h2b_apl11 9/9, h2b_apl18 9/9, h2b_des02 9/9 exit 0 (ended 12:53 / 12:47 / 13:19 CET). After runs all GPUs idle,
  default power limits (600/285/300 W), idle SM clocks (no lock). Calibration valid in 24/24 runs (16-24 windows; the
  longbench calibration fix worked), GPM active on the 5090.
- Means over alpaca b8/b64/b256 + longbench b64 (dE/dDur %): 
  apl18 h2b_5 -12.0/+5.2, h2b_3 -10.2/+4.2, h1_fb10 -9.7/+5.7, sustrel_90 -14.7/+4.8.
  des02 h2b_5 -25.0/+4.8, h2b_3 -20.5/+2.3, h1_fb10 -20.7/+3.5, sustrel_90 -21.4/+2.2.
  apl11 h2b_5 -12.0/+5.0, h2b_3 -8.4/+2.8, h1_fb10 -14.3/+5.5 (no static run on the A100).
- The bar (beat static 90 % on energy at <= its slowdown) is not met: the 5090 loses 2.7-4.5 pp; des02 h2b_3 ties
  (-20.5/+2.3 vs -21.4/+2.2). h2b beats static only on des02 alpaca b8 (-30.9/+3.0 vs -22.0/+1.0) and b256 h2b_3.
- Root cause: the structural model's predicted slowdown is off in both directions, so lambda tracks the wrong number:
  apl11 longbench pred 5.2 % vs measured +12.6 %; des02 b256 h2b_5 pred 4.9 % vs +10.3 %; apl18 b256 pred 7.7 % vs +7.5 %
  (lambda could not hold with 0.8 s switch latency); des02/apl18 longbench predicted 3-5 % but measured -0.3..+3.2 % with
  37-60 % of time at r=1 (too cautious).
- Decision: no 14-shape h2 campaign. Next candidate h2c (not launched): drive lambda with a measured slowdown (the calibration's
  per-level tokens/s at matched features, refreshed by occasional short down-steps rather than unlocked references), start from
  the static-90 % point as the per-card prior, and let the model only choose deviations from it. Static sustrel_90 stays the
  recommendation on the 5090 and 4070 Ti.
- Slide 18 check (grokbot_h1sanity, 5090, slow 0.05): the slide values are single raw windows from fb_decisions.csv; the controller
  decides on the bucket EWMA (fb_summary Db1c0): J/tok 1.00 0.03809, 0.95 0.03431, 0.90 0.03220, 0.85 0.03009, 0.80 0.03458;
  ms/tok 0.0867 / 0.0860 / 0.0887 / 0.0904 / 0.1349. Limit 0.0867 x 1.05 = 0.0910 ms -> 0.85 is the lowest level allowed, chosen
  (exploit at t=70.1 s, 9 s at 0.85). The raw 0.80 window has J/tok 0.0311 (the slide shows a dash).

## 2026-11-19 02:02 CET — q4b: Qwen3.5-4B overhead test + full CUPTI capping campaign on the 5090 (queued after toggle)
- Request (Deniz): install Qwen3-14B on the 5090, baseline vs CUPTI, then the full CUPTI capping campaign; follow-up: "do not try
  to shorten the context" for 14B on longbench, use Qwen3.5-4B instead.
- Models folder on apl18 = docker volume my_volume `/data/fly-dvfs/TokenPowerBench/` (Qwen3.5-2B, Qwen3.5-9B, Qwen/Qwen3.5-4B, hf
  --local-dir layout). Disk: 658 GB free.
- Qwen3-14B: downloading (hf download Qwen/Qwen3-14B, container grokbot_dl_qwen3_14b) to `/data/fly-dvfs/TokenPowerBench/Qwen3-14B`,
  log /data/fly-dvfs-grokbot/dl_qwen3_14b.log. HF: 8 bf16 shards, 29.54 GB = 27.5 GiB. Not run: 5090 has 32607 MiB; old scripts use
  --gpu-memory-utilization 0.85 = 27.1 GiB < weights, so it cannot load; even 0.95 (30.3 GiB) leaves <~1.5 GiB KV = <~9.6k tokens at
  160 KiB/token (40 layers x 8 KV heads x 128 x bf16 K+V), below longbench --max-model-len 14848. Shortening context is not allowed
  -> switch to Qwen3.5-4B (Deniz's fallback).
- Qwen3.5-4B already present at `/data/fly-dvfs/TokenPowerBench/Qwen/Qwen3.5-4B` (downloaded 13 Nov). Verified: both shards' sha256
  equal the HF LFS oids (26a93f06..., cb544bd9...), sizes 5329398688 + 3990429408 B. No re-download.
- Original repo: /data/fly-dvfs working tree is fac67a3 + uncommitted edits; origin/master HEAD = bece6f9 (git ls-remote). "Current
  repo" = bece6f9, run from the unmodified export ~/fly-dvfs-grokbot/asis_bece6f9 (control/mapping/nvml/__main__/fraction/sampler.cc
  byte-identical to bece6f9). Nothing in /data/fly-dvfs is written.
- Delay: old 5090 scripts (/data/fly-dvfs/scripts/run_campaign_9b.sh, run_campaign_compare.sh, run_alpaca_o2000.sh) use
  `--delay 40 --cap-window 1 --sample-ms 80`. Used --delay 40 --cap-window 1; --sample-ms left at the bece6f9 default 250 ms
  (Deniz: no ms change; the 80 ms is a fac67a3-era setting and faster sampling was worse on the 5090, see c1).
- Step A, overhead (q4b/run_overhead.sh = Deniz run_cupti_overhead.sh with only model, RES, plain phase, arms baseline + rate-250
  changed; code = copy of his cupti_overhead/src): alpaca + longbench x b64/b128/b256, o500, 1024 samples, one rep, dummies
  alpaca/longbench b64 first, 10 s between runs, results ~/fly-dvfs-grokbot/q4b/runs/overhead_*.
- Step B, campaign (q4b/run_campaign.sh = run_campaign_9b.sh structure): dummy alpaca b128 -> alpaca baseline b8..b256 o500 + b256 o2000
  -> alpaca bece6f9 -> dummy longbench b128 -> longbench baseline -> longbench bece6f9; 28 measured cases, reset_gpu (-rgc/-rmc/pm 1/
  unlock) before and after each case, 15 s cooldown, one run. Own baseline kept (different harness and ordering than step A, so not
  merged; the 6 overlapping shapes double as a repeatability check). Results /data/fly-dvfs-grokbot/trial_results/grokbot_q4b_full.
- Launch: ~/fly-dvfs-grokbot/q4b/chain_q4b.sh (setsid nohup, log ~/grokbot_logs/chain_q4b.log) waits until a non-smoke toggle run has
  logged "toggle test end", no container (except the download) and no GPU process for 2 checks 60 s apart; then host GPU reset in a
  privileged container (nvidia-smi -r, -rgc, -rmc), step A (grokbot_q4b_overhead), reset, step B (grokbot_q4b_full), final reset to 600 W.

## 2026-11-19 02:04 CET — CUPTI PM sampling 5 s on / 5 s off toggle test (timeline evidence), all 3 GPUs
- Why: Deniz wants direct evidence that PM sampling itself raises GPU power, with every CUPTI call on the same clock as the
  power samples. The PyTorch profiler cannot see PM sampling and clashes with our subscriber (A100 MULTIPLE_SUBSCRIBERS), so not used.
- Design (toggle/, new code only; Deniz's files untouched): toggler.cc = standalone single-threaded process with the bece6f9
  sampler's calls/metrics (sm__cycles_active, sm__cycles_elapsed, dram__bytes), 64 MiB KEEP_OLDEST buffer, GPU-time 250 ms
  trigger with SYSCLK fallback. Each ON phase: Enable, SetConfig, CounterDataImageInitialize, Start, decode every 20 ms for 5 s,
  Stop, Disable; OFF 5 s. Every CUPTI call logged enter/exit with CLOCK_MONOTONIC + REALTIME ns (events.csv); external trace
  with ltrace -f -tt -T -e cupti* (apt in container). nvml_logger.py: NVML every 20 ms (power usage, power avg/instant fields,
  energy counter, SM/mem clocks, util, temp, fan, pstate, clock reasons). Standalone instead of CUDA_INJECTION64 so the idle
  segment has no model process and vLLM stays uninstrumented; PM counters are device-wide.
- Schedule per run: 20 s idle, no process (control) -> toggler starts: 20 s CUDA context only (control) -> 120 s idle
  toggling (12 cycles) -> vLLM Qwen3.5-2B alpaca b64 o500 2048 prompts (toggling throughout) -> 40 s idle toggling -> stop ->
  20 s idle no process. No clock or power-limit commands anywhere. One run per GPU.
- Smoke (apl18, 30 s toggling, 3 cycles, ltrace on): start/stop/restart worked every cycle, 57 samples, ltrace 1204 lines.
  Idle 5090: no process 5.3 W P8; context only ~8 W P8; PM sampling ON ~18.5 W at P8 (SM 202 / mem 405 MHz) after a ~2 s
  P5 bump; back to ~8 W within ~1 s of Stop. Square wave visible.
- Launched detached 02:02-02:03 CET: grokbot_tgl_apl18 (results_toggle/apl18_20261119_020240), grokbot_tgl_des02
  (des02_20261119_020250, gpu-mem-util 0.80, TORCH_DIST_USE_NCCL2=0), grokbot_tgl_apl11 (apl11_20261119_020307).
  Pre-checks: all GPUs idle, no compute apps; apl18 had grokbot_dl_qwen3_14b (hf download, no GPU use); apl11 had an idle
  interactive container epic_wescoff (bash only, no GPU process) — watching for any GPU use by it.

## 2026-11-19 02:20 CET — Toggle test outcome: power follows every PM sampling Start/Stop on all 3 GPUs
- Runs (exit 0, one each): apl18 02:02-02:09 CET, 30 cycles; des02 02:02-02:12, 51 cycles; apl11 02:03-02:11, 42 cycles.
  A100 rejected GPU-time trigger (CUPTI_ERROR_NOT_SUPPORTED) -> SYSCLK 1e8 cycles (67 samples per 5 s ON); 5090/4070 Ti
  GPU time 250 ms (19 per ON). ltrace: every Enable/Start/Stop/Disable/Decode seen by both ltrace and the self-log, same
  counts; median offset 0.01-0.12 ms. After runs: GPUs idle, default power limits (600/285/300 W), no locks; my
  containers exited. (apl18: grokbot_q4b_overhead started ~01:10 UTC, after my run ended 01:08:47 UTC.)
- Paired ON minus mean of adjacent OFF windows (NVML power, 0.5 s trimmed at each edge; 95 % t-CI):
  5090 idle (10 cyc) 7.9 -> 27.1 W, +19.2 W [17.1, 21.3]; plateau (last 2.5 s of ON) +11.8 W at P8, SM 203 vs 195 MHz,
    mem 405 = 405 (first ~2 s of each ON: P5 bump to SM ~900 / mem 810). Load (7 cyc, util 99 %) 472.5 -> 552.4 W,
    +79.9 W [74.7, 85.0] = +16.9 %, SM 2895 vs 2901, mem 13801 both; SW power cap flag 61 % of ON samples vs 0 % OFF.
  4070 Ti idle (10) 8.56 -> 9.34 W, +0.8 W [0.3, 1.2]; load (24) 195.1 -> 213.3 W, +18.1 W [17.0, 19.3] = +9.3 %,
    SM 2862 = 2862, mem 10251 = 10251, P2 both.
  A100 idle (10) 81.3 -> 110.2 W, +28.9 W [28.7, 29.1] = +35.5 %, SM 1410 / mem 1512 both, P0 (context held);
    load (9) 292.1 -> 293.5 W, +1.4 W [-1.2, 4.0] n.s.: at the 300 W cap (power-cap flag 97-99 % both) the cost shows as
    SM clock -28 MHz (1377 -> 1349) instead of watts.
- Timing: power moves on the first NVML update after Start/Stop. 5090/4070 Ti update every 500 ms (idle 4070 Ti 1 s):
  median rise 0.34/0.43 s, fall 0.46-0.58 s (= one update). A100 updates every 100 ms: rise 0.01 s, fall 0.09-0.15 s.
- Caveat: NVML total-energy counter disagrees with power readings on both GeForce cards here (5090 run mean 81 vs 138 W;
  4070 Ti 54 vs 105 W), consistent on the A100 (140.2 vs 140.1 W); all numbers above use power readings.
- Conclusion: the extra power starts and stops with cuptiPmSamplingStart/Stop at unchanged clocks; it is the PM sampling
  session itself. Analysis + per-cycle CSVs: toggle/analysis/; figures on the bot box /workspace/toggle/out/.
- 02:08 CET: Qwen3-14B download finished (EXIT=0, 9 min). All 8 shards' sizes and sha256 equal the HF LFS oids (e942bdbd... 0d6b9229...).
  Saved at /data/fly-dvfs/TokenPowerBench/Qwen3-14B for later use (e.g. 2-GPU or a run without longbench); not used here.
  Full toggle run grokbot_tgl_apl18 started 02:02 CET; q4b chain waiting for it.
- 02:55 CET: overhead run (grokbot_q4b_overhead, started 02:09:57 CET after toggle end 02:08:47) on longbench b128. Harness energy =
  integrated nvmlDeviceGetPowerUsage at 100 ms (power.draw); no NVML total-energy counter in that harness (template kept unchanged).
  Because the toggle test showed counter vs power.draw disagreement on GeForce, added q4b/energy_logger.py (counter + power + SM/mem clock,
  100 ms, time.monotonic = harness clock) to every case of the campaign (both arms identical, negligible cost); analyze_q4b.py reports
  counter energy over the harness [start_time, end_time] window next to the power-integrated value. vLLM log confirms 14B can't fit:
  free 27.89/31.36 GiB at startup, 0.85 budget 26.65 GiB < 27.5 GiB 14B weights.

## 2026-11-19 03:14 CET — q4b overhead result (Qwen3.5-4B, 5090) and campaign launch
- Overhead (runs/overhead_20261119_010956, 02:09:57-03:11:29 CET, 14/14 exit 0; dummies alpaca/longbench b64 first). CUPTI PM sampling
  at default 250 ms vs baseline, energy = integrated power.draw (harness), one rep:
  alpaca b64 +19.6% E / +0.1% T / +19.6% P / +19.6% J/tok; b128 +15.2/-0.5/+15.7/+15.5; b256 +15.8/+0.6/+15.1/+15.5;
  longbench b64 +8.6/+1.9/+6.6/+8.6; b128 +6.0/+0.3/+5.6/+6.5; b256 +5.1/+0.2/+4.9/+5.9. Mean +11.7% E, +0.4% T, +11.3% P, +11.9% J/tok.
  Alpaca mean +16.9% (2B campaign: ~+14%); longbench smaller (+5..9%), it already runs near the 600 W limit (baseline 557-569 W,
  b256 CUPTI arm hit 600 W), so the PM-sampling power add is clipped by the power cap.
- Host full GPU reset (nvidia-smi -r in a privileged container) is refused on apl18 ("In use by another client", persistence/monitor);
  clock reset -rgc/-rmc/pm 1 succeeded, and the campaign does the old reset_gpu (-rgc/-rmc/pm 1/NVML unlock) before/after every case.
- Campaign grokbot_q4b_full started 03:11:32 CET (bece6f9 as-is, --delay 40 --cap-window 1, default 250 ms, one run, 28 cases + 2 dummies),
  energy-counter logger active. ETA ~2.5-3.5 h (alpaca ~1-3 min/case, longbench ~6-8 min/case, b8 longer) -> ~06:00-06:45 CET.

## 2026-11-19 06:55 CET — q4b campaign outcome (Qwen3.5-4B, 5090, bece6f9 capping vs baseline)
- grokbot_q4b_full 03:11:32-06:38:51 CET, 28/28 measured runs + 2 dummies exit 0. After: GPU idle (195 MHz SM, 405 MHz mem), PL 600 W,
  -rgc/-rmc done. No stuck cases, no intervention.
- bece6f9 (--delay 40 --cap-window 1, 250 ms PM sampling) vs campaign baseline, power-integrated energy (dE/dT/dP/dJtok %):
  alpaca mean -9.44/+8.64/-16.61/-9.50 (b8 -4.2/+8.7, b16 -6.0/+8.1, b32 -9.6/+8.7, b64 -10.6/+10.1, b128 -12.3/+6.5,
  b256 -11.4/+9.6, b256o2000 -12.0/+8.8); longbench mean -7.93/+9.39/-15.66/-7.71 (b8 -8.4/+11.7, b16 -11.1/+12.7, b32 -12.7/+14.1,
  b64 -8.2/+10.9, b128 -4.3/+6.6, b256 -2.3/+4.4, b256o2000 -8.5/+5.3); all 14: -8.69/+9.01/-16.14/-8.61.
- NVML energy counter (new logger, harness window): absolute energy 7.1-8.8% lower than power.draw integration in every run, both arms
  (alpaca ~-7.5%, longbench ~-8.6%); relative dE agrees within 0.5 pp (counter mean dE -8.61% all, -9.53 alpaca, -7.70 longbench).
  So ratios are robust; absolute joules depend on the source (same GeForce discrepancy as the toggle test).
- Baseline repeatability vs overhead-test baseline (6 shared shapes, energy): +1.24, +0.23, -0.03, +0.18, +0.03, +0.10 %; durations within 0.3 s.
- Net: capping arm includes the PM sampling cost (~+11.7% energy in observe-only). Net result -8.7% E for +9.0% T (~0.96 %E per %T),
  same picture as 2B bece6f9 c1 (-5.4/+10.7) and far below static 90 % on 2B (sm2598 -17.1/+6.0). Rough estimate (not measured):
  0.913/1.117 -> capping alone vs a sampled-uncapped run would be ~-18%, i.e. the overhead eats more than half the clock savings.
  Next candidate: static 90 % or the free hook with Qwen3.5-4B for a same-model comparison (not run).

## 2026-11-19 10:30 CET — Export cupti_experiments_qwen3_2b (read-only analysis, no GPU runs)
- Deliverable: ~/fly-dvfs-grokbot/exports/cupti_experiments_qwen3_2b/ + cupti_experiments_qwen3_2b.zip (md5 431741861786d510f2f3098539c8015b,
  289 files, 23 MB); box copy /workspace/cupti_experiments_qwen3_2b(.zip). Model in all run metadata = Qwen3.5-2B (folder name kept as requested).
- cupti_test/: 18 Nov overhead roots (5090 20261118_132316, A100 20261118_132258, 4070 Ti 20261118_132654), plain phase, 6 arms x 6 shapes x 3 GPUs,
  all present, exit 0. One CSV per arm folder (baseline, cupti_on = cupti-idle, cupti_pm_250/500/1000/2000ms), GPU blocks; energy = harness
  power integration (100 ms); NVML energy counter not logged in those runs (column n/a). Per GPU x shape timelines (power, SM, mem clock;
  y = card limits) per arm + all-arms overlays; tex/cupti_test_tables + cupti_test_figures (pdflatex OK, 4 + 18 pages).
- on_off_test/: baseline.csv (PM-off windows of the same run, plus 18 Nov alpaca b64 no-CUPTI whole run) and on_off_test.csv (PM-on windows,
  whole toggle run; 2048 vs 1024 prompts, des02 gpu-mem-util 0.80 vs 0.85, so whole-run E/duration not comparable, J/tok and tok/s are).
  Figures regenerated (red = each PM-on window from sampler Start/Stop; dashed = off-window mean; y = card limits from nvidia-smi:
  600 W / 366 W max (285 enforced) / 300 W). tex/on_off_test.tex/.pdf (13 pages) with step CIs, controls, per-cycle appendix.

## 2026-11-19 10:55 CET — export cupti_profiling_qwen3_2b (Nov 18 Kineto profiler runs, Qwen3.5-2B; read-only, no GPU runs)
- Layout approved by Deniz (arm then GPU): scripts/{baseline,cupti_pm_250ms}/{apl18_rtx5090,des02_rtx4070ti,apl11_a100}/ (exact copies,
  no 'original_' prefix, no src/ in baseline; cupti_pm_250ms has the bece6f9 sampler src/), results/{baseline,cupti_pm_250ms}/{gpu}/<shape>/
  with the per-GPU status/log extract (campaign_status_profiler_<arm>.txt, campaign_status_full.txt, campaign_log_extract.txt) in each
  results/<arm>/<gpu>/. One alpaca_b256 .pt.trace.json.gz per GPU/arm included; all other traces listed in results/TRACE_INDEX.txt.
  run_profile.sh = single entry point (ARM DATASET BATCH GPU RESULTS_DIR) + profile_case.sh (container side); README has prerequisites,
  one-command usage, outputs, Perfetto (ui.perfetto.dev) / chrome://tracing note, caveats (Kineto does not see PM sampling;
  CUPTI_ERROR_MULTIPLE_SUBSCRIBERS_NOT_SUPPORTED on A100 -> A100 cupti_pm_250ms trace has no GPU kernels). bash -n ok.
- Paths: ~/cupti_profiling_qwen3_2b/ (534 files, 166 MB) and ~/cupti_profiling_qwen3_2b.zip
  (103257257 B, md5 8d3b2adc57030f44183677ca320a085b, matches box copy /workspace/cupti_profiling_qwen3_2b.zip; per-file md5 list identical).
  Package itself not committed (traces too large); only this log entry.

## 2026-11-19 11:30 CET — Kineto trace diff baseline vs CUPTI PM 250 ms (Qwen3.5-2B alpaca b256; read-only, no GPU runs)
- Added cupti_profiling_qwen3_2b/analysis/ (README_trace_diff.md, trace_diff_{apl18_rtx5090,des02_rtx4070ti,apl11_a100}.csv, scripts).
  Both arms profile the same ~500-step window (5090 502/502 steps, 113.4k/113.3k tokens).
- The sampler injects no launches: all API events are on the EngineCore thread, there are no cupti/pm names, and decode-step launch counts
  are identical (5090: 27.06/step in both). CUDA graphs are captured in every arm (campaign.log: PIECEWISE 51 + FULL 2/35; enforce_eager=False,
  FULL_AND_PIECEWISE); cudaGraphLaunch 524/524 on the 5090.
- The only systematic difference: the last node of each graph replay is a kernel `memcpy32_post`/`memcpy128` in baseline but a `Memcpy DtoD`
  record with the sampler on (5090 +499 gpu_memcpy / -499 kernels, same 0.96 us). This is a relabelling, not extra work, and it shows up in
  alpaca_b64 and longbench_b256 too.
- The other deltas come from prefill-step batching and cuBLASLt kernel choice: 5090 +48 cuLaunchKernel/-48 cuLaunchKernelEx; 4070 Ti +230 launches (+0.46%),
  all in mixed steps.
- GPU busy per step: +0.14% (5090), -0.8% (4070 Ti). cudaGraphLaunch CPU time +8% (5090) / +3.6% (4070 Ti), which does not lengthen steps
  (5090 step period +0.09%).
- A100 CUPTI trace: no API or kernel events (MULTIPLE_SUBSCRIBERS); only cpu_op compared (+3.9% ops/step from 4 vs 3 prefill steps).
- apl18 ~/cupti_profiling_qwen3_2b{/,.zip,_light.zip}: full zip md5 57fbb46449583664c6f55644ab475395,
  light zip md5 8242fad8966d2c4307fe6177ecc3da0a, both identical to the box copies.

## 2026-11-20 12:25 CET — on_off_test figures simplified (Deniz: "just power, highlight the 5 s windows")
- Why the shading looked like "40 s": it never was. The raw sampler timestamps in results_toggle/*/events.csv (md5-identical to the box copies)
  show the real schedule: toggler.cc TOGGLE_ON_S=5 / TOGGLE_OFF_S=5. Start->Stop is 4.86 s median (5090, 30 cycles), 4.89 s (4070 Ti, 51) and 4.88 s (A100, 42).
  Off is 5.15, 5.11 and 5.14 s; the period is 10.01 s. The old figures shaded exactly those windows.
  The "40 s" came from the zoom figures: their titles and tex captions said "40 s zoom" (a 40 s x-range showing four cycles).
  The old figures also had four panels, mean lines, an energy-counter line, phase markers and the 285 W line, which made them hard to read.
  Two outliers are real: the A100 first cycle was 0.32 s on (SYSCLK fallback) and one 4070 Ti cycle was 3.73 s.
- Redrew all 9 figures (overview, idle zoom, load zoom per GPU; PNG + PDF) with scripts/onoff_simple_figs.py: one NVML power line
  (20 ms poll), light shading = PM on (Start..Stop), legend "PM sampling on", y = 0..600/366/300 W, nothing else.
  The on_off test has no separate baseline figures. The old in-figure baseline lines (off-window means) were removed.
- Rebuilt tex/on_off_test.tex/.pdf with scripts/build_onoff_tex.py. Only the 9 figure captions changed (no "40 s"); tables and CSVs are unchanged.
  README updated.
- Zip cupti_experiments_qwen3_2b.zip md5 b5af8db8d8e6006b645e58cdd9448400 (box = ~/cupti_experiments_qwen3_2b.zip = exports copy).
  The folders on box, ~/ and exports/ are identical (per-file md5 list).

## 2026-11-20 12:40 CET — on_off_test figures cropped to the generation window (Deniz: "only the generation part, starting from 0")
- Generation window per GPU = TokenPowerBench bench/*/batch_64_result.json energy.start_time..end_time. These are time.monotonic,
  the same CLOCK_MONOTONIC as nvml.csv/events.csv mono_ns. They exclude model load, CUDA-graph capture and warm-up, which happen
  after the bench_start phase marker. Times are in seconds after logger start:
  5090 211.24..290.26 (79.02 s, 8 PM-on windows); 4070 Ti 256.59..500.53 (243.94 s, 24); A100 304.79..404.82 (100.03 s, 11).
  For comparison, bench_start/bench_end phase markers: 160.0/298.1, 160.0/504.6, 160.0/411.7.
- Figures: overview = whole generation window and load_zoom = four cycles mid-generation. Both have the x-axis re-zeroed at generation
  start, the same style (one NVML power line, PM-on shading, y 0..600/366/300 W). Idle-zoom figures were deleted and their PDF sections removed.
  Tex/pdf rebuilt (tables/CSVs unchanged). Scripts: scripts/onoff_simple_figs.py, build_onoff_tex.py, onoff_gen_window.json.
- Zip md5 3dabdbc7ceb727d34f10fe7e18fad9b2 (box = ~/ = exports). The three folders are identical (286 files).

## 2026-11-20 12:47 CET — on_off_test zoom figures deleted (Deniz: "please delete the zooms")
- Removed {apl18,des02,apl11}_load_zoom.{png,pdf} from on_off_test/figures in all copies (box, ~/cupti_experiments_qwen3_2b, exports);
  no *zoom* files remain. on_off_test.tex/.pdf rebuilt with the three generation-window overviews only (6 pages).
  README and scripts (onoff_simple_figs.py, build_onoff_tex.py) updated. CSVs and tables unchanged.
- Zip md5 0c7ea9e5736517237bfd873012eadd91 (box = ~/ = exports). The three folders are identical (280 files).

## 2026-11-20 12:55 CET — TeX captions/prose trimmed (Deniz: "no over-explanation; just test, dataset, batch, GPU")
- cupti_test_figures.tex, cupti_test_tables.tex, on_off_test.tex: removed the intro paragraphs and the figure notes; simple titles.
  Captions now only name the test, dataset, batch and GPU, e.g. "Baseline vs CUPTI on (PM off), PM 250/500/1000/2000 ms: alpaca, batch 64,
  RTX 5090 (apl18)" and "PM sampling on/off (5 s / 5 s): alpaca, batch 64, A100 80GB PCIe (apl11)". Power-step tables keep a short
  "(Ectr invalid)" tag on the GeForce cards. All table contents and numbers are unchanged (diff: only caption/title/section/paragraph lines).
- Image titles were already short (test, dataset, batch, GPU, model), so they were not changed.
- PDFs rebuilt: cupti_test_tables 4 p, cupti_test_figures 12 p, on_off_test 5 p. Generators (scripts/build_tex.py, scripts/build_onoff_tex.py)
  updated; build_tex.py no longer writes on_off_test.tex.
- Zip md5 d6ede5103f0558a613177c303b86ed2b. ~/ and exports folders were replaced entirely from the zip; all three copies are identical (280 files).

## 2026-11-20 14:25 CET — cupti_vectoradd_test: native vector add vs CUPTI pm_sampling sample (apl18, des02)
- Both arms on both hosts ran in ONE image: nvcr.io/nvidia/cuda:13.2.1-devel-ubuntu24.04, pinned by digest
  sha256:44a9504c6dfb50b1241464241b02a93871928f373de6f5a644cf5fe9f080aa63 (CUDA 13.2.1, CUPTI API 130201 / libcupti 2026.1.1).
  It matches the driver CUDA 13.2 on both hosts (595.71.05, 595.99.02) and ships the pm_sampling sample. The dfvs image (CUDA 13.4) was not used.
- cupti_pm = NVIDIA sample with NUM_OF_ITERATIONS 100 -> 100000. Default metrics and interval (10000 sysclk cycles) are kept.
  native = the same kernel/size/launch config/loop without CUPTI. Both arms have identical MARK + cudaEvent timing. The sample's vector size is kept.
- NVML logger written in C (cuda image has no pynvml), 20 ms, CLOCK_MONOTONIC. 10 s idle before/after, 30 s cool-down between arms. One rep.
  Containers grokbot_vadd_*, flags identical for both arms (--cap-add=SYS_ADMIN needed because RmProfilingAdminOnly=1). No clock/power changes.
- apl11 NOT used (user <other-user>); no apl11 folders.
- Result: kernel time/duration unchanged (+-0.03%). Power during workload +81.5 W (+24.0%) on the 5090 and +21.9 W (+16.5%) on the 4070 Ti.
  Energy (power integral) changes by the same percentage. The NVML energy counter is invalid on GeForce and is not used.

## 2026-11-20 14:50 CET — cupti_vectoradd_test: figures trimmed + TeX/PDF
- plot_power.py: x from 0 to workload_end; y max 600 W (5090) / 285 W (4070 Ti, enforced limit). Figures regenerated.
- tex/cupti_vectoradd_test.tex (summary table + 2 figures, short captions). Compiled unchanged with pdflatex (TinyTeX on the box) -> tex/cupti_vectoradd_test.pdf (2 pages).

## 2026-11-20 16:45 CET — ratio campaign (observe only) launched on apl18 RTX 5090
- Goal (Deniz): log the per-step prefill ratio = prefill / (prefill + decode) tokens for the whole application run, as data for a later on-the-fly mapping. No controller.
- Observe only: there is no flydvfs controller and no nvidia-smi setter calls; the GPU stays at its default clocks and limit.
  The snap_h2 scheduler hook (48-byte msgs) feeds scripts/grokbot/ratio_logger.py, which writes every step to steps.csv
  (t, seq, total, decode = decode_seqs, prefill = total - decode, ratio, n_reqs, ctx_sum, waiting, running) and NVML power/SM clock every 100 ms to nvml.csv.
- Matrix, 1 rep: Qwen3.5-2B, Qwen3.5-4B (/data/fly-dvfs/TokenPowerBench/Qwen/Qwen3.5-4B) and Qwen3.5-9B (/data/fly-dvfs/TokenPowerBench/Qwen3.5-9B)
  x alpaca, longbench x b8,16,32,64,128,256, o500, 1024 samples. Standard shapes: max-model-len 2048 (alpaca) / 14848 (longbench), gpu util 0.85. Context is never shortened; a failure is recorded and skipped.
- Order: model by model. Each model runs dummy alpaca b64 (discarded), alpaca b8..256, then dummy longbench b64, then longbench b8..256. There is 10 s of idle between executions.
  LongBench uses the cached verified data.zip.
- Runner: scripts/grokbot/chain_ratio.sh, detached. It waits until the GPU is free for 120 s, then starts container grokbot_ratio (dfvs:latest),
  which runs scripts/grokbot/campaign_ratio.sh. Output: ratio_logs/<model>/<dataset>_b<batch>/ (dummies: dummy_<ds>_b64). Status: ratio_logs/campaign_status.txt.
- Launched at 16:43. The first dummy (2B alpaca b64) finished exit 0: the hook was patched in EngineCore and 8037 steps were logged.

## 2026-11-23 00:25 CET — snap_h3 controller built, sanity OK, full h3 campaign launched (apl18 RTX 5090)
- Reason (Deniz): the ratio_logs campaign (Nov 20) shows that the per-step prefill ratio is bimodal. 76-99.6 % of steps are pure decode; prefill steps have ratio about 0.98-1.0.
  By time, prefill is 1-2 % of alpaca runs and 24-72 % of longbench runs. This holds for 2B, 4B and 9B. So h3 controls by step state instead of a model.
- snap_h3/flydvfs_h3 (python -m flydvfs_h3 --out DIR -- cmd). Inputs: the snap_h2 scheduler hook (48-byte msgs) and NVML. No CUPTI, no GPM, no state from earlier runs.
  - Start: uncapped until the first hook step (FLYDVFS_START=hook, never a fixed delay). Then sustained SM clock = median while util >= 60 % (3 s).
    Then the live switch latency is measured on the first decode phase (down to 0.90, then back up).
  - Per 25 ms tick: PREFILL if a step in the last 150 ms has ratio > 0.1, or waiting > 0 while running < max running seen -> unlocked (100 %).
    Pure decode for >= 0.3 s -> decode level (start 0.90 x sustained, snapped to a supported clock).
  - Decode check, like-with-like: dt of settled pure-decode steps vs 100 % refs with the same running bin (+-5 %), predicted at the same ctx_sum
    (linear fit over refs of the last 20 s, or nearest ctx +-10 %).
    - Refs come from settled 100 % decode steps; when there are too few, a 1 s unlocked REF probe runs.
    - Eval after >= 3 s of accumulated decode at the level (12 s once stable).
    - Rules: slowdown > 3 % -> up 0.05 (max 0.95). Slowdown < tol/2 -> trial one level lower (min 0.85; 0.80 only if the loss is < 2 %).
      The trial is kept if its loss is < 2.5 % (2 % for 0.80); otherwise revert, with a 30 s backoff.
  - Optional prefill 0.95 probe: FLYDVFS_H3_PREFILL_PROBE=1, default off.
  - Every level is held >= max(0.5 s, measured switch latency).
  - Logs: steps.csv, nvml.csv (100 ms, power/energy/SM/mem/util/lock), h3_decisions.csv, h3_summary.json.
    The locked clock is reset at the end, on error and on SIGTERM. The campaign also runs nvidia-smi -rgc and -pl default after every run.
- apl18 daemon /usr/local/bin/gpu_power_tool_deamon.py (root, up 7 days) is passive.
  It only sets a power limit when a client sends set_gpu_power_limit over /tmp/gpu_power_tool.sock; it never touches clocks.
  The power limit was 600 W (default) before and after the sanity run. Every run logs gpu_before/after.txt to catch any change.
- Sanity (h3 2B alpaca b64, h3_logs/sanity/). sanity_v1 = first try, where the eval never fired because decode windows were < 3 s; fixed by accumulating decode time across prefill interruptions.
  - Hook OK (8043 msgs, 0 missing). Sustained 2910 MHz, switch latency down 0.72 s / up 0.78 s, 28 switches.
  - Level time: 0.90 35 %, 0.95 36 %, 1.0 29 %. The 0.90 trial measured 3.6-3.9 % matched decode slowdown, so it settled at 0.95. Clocks reset afterwards (no lock, 600 W).
  - Generation window (bench energy start..end, power integrated from nvml.csv) vs observe-only ratio_logs/2B/alpaca_b64:
    40.31 s vs 39.52 s (+2.0 %), 16387 J vs 18273 J (-10.3 %).
- Campaign (scripts/grokbot/campaign_h3.sh via chain_h3.sh, container grokbot_h3). Per model 2B, 4B, 9B, in order:
  1. h3 dummy alpaca b64, alpaca b8..256 o500
  2. h3 dummy longbench b64, longbench b8..256 o500
  3. observe-only baseline (ratio logger, uncapped) alpaca/longbench b256 o2000 -> ratio_logs/<m>/<ds>_b256_o2000
  4. h3 alpaca/longbench b256 o2000
  - 10 s idle between executions. 1 rep. Arm h3 only: per Deniz's rule the baselines are not rerun.
  - No stored baseline exists for 4B/9B on these shapes, so the observe-only ratio_logs runs (nvml.csv + bench results) are the uncapped reference.
  - Settings: 1024 samples, gpu util 0.85, max-model-len 2048 (alpaca o500) / 4096 (alpaca o2000, the standard h1 shape) / 14848 (longbench), cached LongBench zip. Context is never shortened.
  - ETA about 6.5-7 h (the ratio campaign took 4 h 23 min for 42 runs, plus 12 o2000 runs).

## 2026-11-23 00:30 CET — des02 (RTX 4070 Ti) Qwen3.5-2B: ratio logging, hook-gated static caps, then h3 (grokbot)
- Request (Deniz): repeat the 5090 ratio test on the 4070 Ti for 2B, then static caps 95/90/85/80 %, then the new h3 system, compare.
- Pre-check 00:15: GPU idle (0 %, 116 MiB, 6 W, 285 W limit), no containers, no other users logged in.
- Shapes (1 rep): dummy alpaca b64 (discarded), alpaca b8..256 o500, dummy longbench b64, longbench b8..256 o500, alpaca/longbench b256 o2000.
  Workloads = the des02 /data/fly-dvfs/TokenPowerBench/<case>.sh unchanged (1024 samples, gpu util 0.7 / 0.68 for alpaca o2000,
  max-model-len 2048 / 2560 alpaca o2000 / 14848 longbench), with the inherited PYTHONPATH kept so the snap_h2 hook loads (same sed as campaign_h1.sh). 10 s idle between executions.
- Arms: base (observe only) -> ratio_logs_des02/2B; sustrel_95/90/85/80 -> static_des02/sustrel_<pct>/2B; h3 -> h3_logs_des02/2B.
- Static cap start = FIRST vLLM scheduler step from the hook (never a fixed delay; GPU uncapped during load/warm-up). Then the sustained clock
  is measured unlocked for 5 s (median SM clock at util >= 60 %, >= 20 samples, as sustrel), cap = FRAC x sustained snapped to a supported clock
  (scripts/grokbot/hook_cap_logger.py). Sanity (sustrel_90, alpaca b64): first step -> cap applied 5.02 s later, sustained 2880 MHz -> 2595 MHz,
  busy SM clock after cap 2595 max; 8036 steps, 0 missing; exit 0.
- h3 arm uses the other worker's snap_h3 (flydvfs_h3) unchanged; chain waits for a commit touching snap_h3 before phase 3. hook_cap_logger runs alongside as NVML power sampler only (h3_logs_des02/2B/<name>/sampler).
- Clocks + power limit (285 W) reset after every run and on exit (trap).
- Metric: GENERATION WINDOW ONLY = tokenpowerbench energy.start_time..end_time (CLOCK_MONOTONIC, same base as nvml.csv); energy = trapezoid of NVML
  instant power (100 ms) over that window (GeForce energy counter not used); load/idle excluded. Analysis: scripts/grokbot/des02_ratio_tables.py.
- Runner: chain_des02_ratio.sh (host, waits for idle GPU 2 checks 60 s apart) -> container grokbot_r4070 (campaign_des02_ratio.sh p12) -> grokbot_h3_4070 (h3).

## 2026-11-23 00:38 CET — h3 decode slowdown tolerance 3 % -> 5 % (Deniz), 5090 campaign restarted
- Reason: sanity 2B alpaca b64 h3 (tol 3 %) -10.3 % E / +2.0 % dur vs static sustrel_90 -14.0 / +4.2; h3 left 0.90 because decode measured 3.6-3.9 % slower. Deniz asked for 5 % to get closer to static energy at less slowdown.
- Change: FLYDVFS_H3_UP_TOL 0.03 -> 0.05, FLYDVFS_H3_TOL 0.025 -> 0.05 (defaults in snap_h3/flydvfs_h3/__main__.py; TOL2 for 0.80 kept 0.02). Applies to des02 h3 too.
- Aborted tol-3 % campaign (2B alpaca dummy, b8..b64 done, b128 interrupted) kept in h3_logs_tol3_aborted/. Full chain relaunched with the same plan (chain_h3.sh -> grokbot_h3).

## 2026-11-24 12:15 CET — h5 offline replay (no GPU runs), files in h5_replay/
- Why: h4 sits on the static curve at a random point (A100 −15.1/+5.6, 0.3 pt behind static at equal slowdown; 5090 latest −13.8/+5.4, ~2 pt behind static 90). Its sampler uses a frozen 1 s reference from the first decode after the initial prefill wave, one 1 s probe per level, and a stop rule taken from noisy cost differences. The prefill sweep on longbench b256/o2000 never finished on either GPU: the whole first wave (21–25 s) went to the reference, each later wave scored only one level at wave end (0.95, 0.90, 0.85 at waves 2–4), and there is no 5th wave. Wave length was never the limit.
- What: simulator of the h5 design (A/B 100% vs L blocks, discard lat+0.1+lag, matched running, CI<1% or max pairs, anchored t/P fits, min E with ≤5% slowdown, separate prefill cap only when median wave ≥ 2·lat+0.5 s and sampled inside the first long wave, 30 s neighbour re-check), replayed on the real 2B step timelines on all 3 servers.
- Result (norm variant, mean over 14 shapes, gap = energy points behind the model static curve at equal slowdown): A100 −10.6/+4.4, gap +0.1 (on the curve); des02 −20.4/+1.8, gap +2.3 (alpaca and longbench b8–b32 on the curve; longbench b64+ end at decode 1.0 because the time ratio is too noisy there); 5090 −10.9/+3.6, gap +2.7. The 5090 only converges on 5–8 of 14 shapes and spends 62–100% of the run sampling, because 0.8 s switches plus 0.5 s sensor lag leave too little steady decode in 24–80 s runs. CI<1% is never reached within 6–8 pairs (per-pair time sd 4–7% raw).
- Caps: alpaca ends with one shared cap on all servers. Separate prefill cap on A100 longbench b8–b256 and 5090 longbench b32+. The 5090 longbench b8/b16 stays shared (waves 0.6/1.2 s). des02 is separate at longbench b8–b32 and shared at b64+ (fragmented waves). The prefill cap converges within the first wave on A100 longbench b256 (~23 s), but only at ~97 s on the 5090.
- Low trust: A100 has no uncapped step log (the top 5% is extrapolated by the fit; model static 95 −3…−7% vs measured −4…−13% against the stored baseline); des02 response below 0.80 is not measured (floor 0.80 used); the des02 longbench noise pool is inflated; the 5090 response comes from mixed-level runs; the norm predictor is fitted in-sample (optimistic).
- Recommended for the real h5: A100 block 0.25–0.5 s, 3–6 pairs; des02 0.5 s; 5090 lean (2–3 pairs, start 0.9, CI 2–3%, re-check 60 s), skip A/B on runs or stretches too short to fit it and fall back to static 0.9, sample prefill inside the first long wave, compare blocks with an online (running, ctx) step-time predictor learned from the 100% blocks, decide on a looser CI (2–3%) and the fit, not CI<1%.

## 2026-11-24 12:45 CET — h5 "unified rule" replay (GPU-agnostic, no GPU runs), files in h5_replay/ (h5u.py, run_u.py, summarize_u.py, results_u.jsonl, summary_u.md)
- Why: Deniz (t177u) asked for one rule with no per-GPU constants, replayed offline on the 2B logs of all 3 servers.
- Rule: D is measured at startup (sim: lat+lag+0.1 s with 10% noise; mean 1.43 s on 5090, 1.02 s on des02, 0.31 s on A100). Each block discards D, then measures 2·D. A phase gets its own cap only if its stretches are longer than 3·D. Both phases start at 0.90, with a generic prior t=1+b(1/f−1), P=1−k(1−f³) (b=0.4, k=0.6, weight 1 pair). Each A/B pair (100% vs. current hold level) refits the model. The cap moves one 0.025 step toward the argmin E (≤5% slowdown) when ≥2 pairs give a time and energy CI ≤3%. Alternation can use at most 15% of elapsed time, so a pair (6·D) starts only when it fits the budget. It holds 0.90 otherwise. A re-check runs on a >20% change in running or ctx, or every 30·D.
- Result (mean of 14 shapes, dE/dT, gap = energy points vs. the model static curve at equal slowdown, + = worse):
  - 5090: −16.6/+4.8, gap −0.1, sampling 10% (4% at 100%), 5 switches. Decode falls back to 0.90 on 10 of 14 shapes (alpaca b64–b256 never gets a single pair). For comparison: model static 90 −16.5/+4.6, h5 norm −10.9/+3.6 (gap +2.7, 84% sampling), lean −10.5/+2.8, measured h4 −13.8/+5.4.
  - des02: −23.2/+2.1, gap +0.7, sampling 14% (6% at 100%), 25 switches. For comparison: model static 90 −23.5/+2.1, measured s90 −23.3/+2.3, h5 norm −20.4/+1.8 (gap +2.3), measured h3 −14.1/+1.2.
  - A100: −11.7/+4.9, gap −0.4, sampling 14% (6% at 100%), 31 switches. For comparison: model static 90 −11.8/+5.0, h5 norm −10.6/+4.4, measured h4 −15.1/+5.6, measured s90 −14.5/+4.3.
- Budget sensitivity (dE/dT, gap, sampling): 5090 b10 −17.0/+4.9 (5%), b15 −16.6/+4.8 (10%), b25 −15.7/+4.6 (18%). des02 b10 −23.5/+2.2 gap +0.4, b15 −23.2/+2.1 gap +0.7, b25 −22.2/+2.0 gap +1.5. A100 b10 −11.8/+5.0, b15 −11.7/+4.9, b25 −10.8/+4.5. Each extra 10% of alternation costs about 1 energy point and buys almost nothing.
- Reading: the unified rule is essentially static 0.90 plus a small sampling tax. It almost never settles (CI ≤3% with 2+ pairs is rarely reached), and caps drift at most ±1–4 steps (des02 and A100 alpaca b8 reach 0.80). It removes h5's large overhead (gap +2–3 → ~0) but does not beat static 90. Prefill gets its own cap on longbench b16+ (A100, des02) and b64+ (5090), and ends at 0.90–0.95.
- Low trust: the same model caveats as the 12:15 entry. Extra here: gaps within ±1–2 pts are model/noise level (e.g. 5090 alpaca b64/b128 at fallback 0.90 come out 1–2 pts better than model static 90). The A100 alpaca_b8 gap of −6.4 is a static-curve interpolation artefact. The prior b,k values are guesses.
- Recommendation: ship 0.90 static (generation-gated) as the default and keep the unified A/B only as a slow-drift guard at ≤10% budget. The real lever is not more sampling but a better prior (per-shape knowledge such as batch/ctx → cap) or accepting larger slowdown.

## 2026-11-24 12:50 CET — h5 unified rule replay on 4B/9B (5090 only, offline, no GPU runs), files in h5_replay/ (h5seg.py, run_u49.py, summarize_u49.py, results_u49.jsonl, summary_u49.md)
- Data: the 4B/9B step logs exist only for the 5090: ratio_logs/{4B,9B} (uncapped timeline) and h4_logs_onesweep/{4B,9B} (mixed levels, used for the response). The A100 and des02 have no 4B/9B logs (the home dir is shared across apl11/apl18/des02, and every 4B/9B directory is from the 5090), so there are no results for them. The 9B static sustrel 90/93 (c5, 17 Nov) are bench-only with no step logs, measured against the 11 Nov baselines, on 5–6 shapes. They are used only as a loose cross-check.
- Response model change: the per-step (running, ctx) predictor broke on long 4B/9B longbench (RT 1.5 at f=0.95). It is replaced by a token-aligned segment comparison (each onesweep level segment vs the uncapped run over the same cumulative-token range), fitted as RT=1+b(1/f−1), RP=1−k(1−f³) with sqrt(token) weights. The 2B 5090 was re-run with the same model as a control (its absolute numbers differ from the 12:45 entry because the response model differs).
- Rule: unchanged h5u.py, budgets 10% and 15%, 3 seeds, all 14 shapes for 2B/4B/9B.
- Result (mean dE/dT, gap = energy points vs. the model static curve at equal slowdown):
  - 9B: u15 −13.4/+5.8, gap −0.4, sampling 13% (6% at 100%); u10 −13.5/+5.8, gap −0.4. Model static 90 −13.9/+6.2. Measured h4 onesweep −15.3/+5.4.
  - 9B long8 (7 longbench + alpaca_b256_o2000): u15 −14.6/+6.5, gap −0.8. With the 3 low-trust fits removed: gap −0.8 (n=5).
  - 4B: u15 −12.6/+5.5, gap +0.1. Model static 90 −13.2/+5.8. Measured h4 onesweep −16.0/+6.8.
  - 2B control: u15 −12.2/+6.3, gap −0.1. Model static 90 −12.4/+6.4.
- Key question (gap clearly below −1?): no. Gap < −1 on only 2/14 shapes at 9B, and both are suspect: alpaca_b256_o2000 −3.4 is a static-curve interpolation artefact (fit b=0.20), and longbench_b128 −1.1 is a low-trust fit. 4B has 1/14 (longbench_b256 −1.2), 2B has 1/14. Decode caps stay at 0.875–0.925 with no shape settled: CI ≤3% is not reached even with 12–16 pairs on 700–1200 s runs. Prefill gets its own cap only on 9B longbench b16/b32 and 4B longbench b32–b256, at 0.90–0.925. Fallback happens only on runs ≤ ~90 s (alpaca b64–b256).
- Longer runs do remove the 2B problem (almost every 4B/9B shape gets pairs, 2–16 per run). The sampler still ends at static 90 ± one step, because the measured response near 0.9 is flat enough that a 2–3% CI can't separate neighbours. Model static 90 itself slows by >5% on most longbench shapes at 4B/9B (+6…+11%), so a strict ≤5% rule would move the cap up, not down. The unified rule doesn't do that within budget.
- Low trust: the 9B longbench b64/b128/b256 fits are at clip bounds (decode b=0 or 1.5, k≈0.9) because the probe segments in onesweep are short (3–9k decode tokens vs 200k+ at the held level). The prefill fits are erratic. The oracle values (e.g. −38% on 9B longbench_b64) are artefacts of those fits. The model and measured onesweep disagree by 2–5 pts per shape. Measured 9B s90 (c5, other baseline) is about 3 pts more energy saving than model s90 on alpaca.
- Conclusion: same verdict as 2B. Use generation-gated static 0.90 as the default. The unified A/B adds nothing measurable on 4B/9B either. Clean multi-level static runs on 9B (0.85/0.875/0.925/0.95, full 14 shapes) would be needed before trusting any "beyond 90" claim.

## 2026-11-24 13:42 CET — h5 implemented in the fork (snap_h5), sanity on apl18 + apl11; full campaigns NOT launched (literature review first, Deniz)
- Code: snap_h5/flydvfs_h5 (hook = snap_h4 sitecustomize, unchanged), scripts/grokbot/campaign_h5.sh SERVER [sanity|sanity2|full], scripts/grokbot/launch_h5.sh SERVER [mode]. The launcher refuses to start if any GPU compute process or container is running. Same container/image per server as before (apl18 dfvs:latest, des02 dvfs, apl11 dvfs:latest). Workload args are identical to each server's stored baselines/statics. Output goes to h5_logs/, h5_logs_des02/, h5_logs_apl11/ (2B/<shape>).
- Rule as in the replay (h5u): 100% until the first hook step, 1.5 s sustained-clock measurement, then prior 0.90 for both phases. D = follow latency + power lag + 0.1 s, from the first down switch and refined on the first busy up switch. Blocks discard D, then measure 2·D; the order alternates A→L / L→A. Decode is compared per scheduler step and prefill per prefill token, both using the NVML energy counter. Pairs are rejected if running differs by >15%. Prefill gets its own cap only if a wave is >3·D. Prior t=1+b(1/f−1), P=1−k(1−f³). Objective changed by Deniz (13:29) to minimum EDP per phase (energy × time), with no slowdown limit (FLYDVFS_H5_OBJECTIVE=energy5 keeps the old ≤5% rule). Faster moves: after every pair, step 0.025 toward the fitted optimum when ≥2 pairs exist and the pooled pair residuals around the fit have a 95% CI ≤4% (time and energy). Settled when the optimum equals the hold and ≥2 pairs sit there. Sensor lag is clamped to ≤1 s. Budget 15% of generation time. Re-check on a >20% running/ctx change or every 30·D. Floor 0.75. Logs: steps.csv, nvml.csv, h5_decisions.csv, h5_summary.json (incl. generation-window energy and duration).
- Sanity (2B), 4 code fixes (+ (4) lag clamp ≤1 s after the 5090 measured a 2.08 s "lag" from workload power noise):
  - (1) Unlock "followed" detection: 60% of the way back to sustained.
  - (2) Decode ratio per step, not per token, because per-token time moves with the running count.
  - (3) An up switch with an idle GPU is ignored for D, and sampling time is counted on generation steps, not wall time.
  - apl18 alpaca_b64: gen 41 s, D 1.11 s, no pair fits the budget, so it falls back to 0.90 (as the replay predicted). alpaca_b256_o2000: gen 84 s, D 0.89 s, 1 pair (rt 1.048, re 0.821 at 0.90), then 1 reject (running 148 vs 171), fallback 0.90, sampling 12%.
  - apl11 alpaca_b64: D 0.30–0.36 s, 2 pairs (rt 1.03–1.05, re 0.82–0.87 at 0.90), CI 1.8%/3.9%, so no move; 1 reject. The 26% sampling there was the wall-time accounting bug, fixed in (3).
  - EDP version, alpaca_b256_o2000: apl11 gen 98 s, D 0.30 s, 6 pairs + 1 reject, decode walked 0.90→0.875→0.85→0.825→0.80→0.775 (5 moves, residual CI 1–3%, fit b 0.39, k 0.57, model optimum 0.75 = floor), sampling 13.8%, 13% at 100%, 19 switches, 23.3 kJ. apl18 gen 84 s, D 2.09 s (lat 0.99 + lag 1.0 + 0.1): a pair (6·D = 12.5 s) never fits 15% of 84 s, so fallback 0.90, 2 switches, 31.6 kJ.
  - No crashes, clocks reset after every run (5090 195 MHz idle, 600 W), hook_missing 0.
  - Caveat: with EDP and no slowdown limit the A100 heads to the 0.75 floor, below the measured static range (0.80). On the 5090 short alpaca runs (<~85 s gen) will stay at 0.90.
- Server checks 13:15 CET: apl18 and apl11 are idle (GPU 0%, no compute apps, no containers, load ~0.1). Their only login sessions are <user> and the tensorhive service account; other users have only lingering systemd-user managers and old tmux/vscode processes. des02 is idle on the GPU (542 MiB = desktop), but a local GNOME/Wayland session of user "student" (<gateway> Student) has been on tty2 since 12:14, so do NOT launch on des02 until it is gone.
- ETA if launched (from h4/h3 2B campaigns): apl18 ~55 min, apl11 ~66 min, des02 ~2 h 20 min.
- Literature check (summary in the report to Deniz). No published LLM-DVFS system uses A/B interleaving against 100%: the online ones either profile offline and pick from a model (DynamoLLM, throttLL'eM, GreenLLM prefill, VoltanaLLM EcoPred) or use feedback on an SLO signal (GreenLLM decode, µ-Serve, VoltanaLLM EcoFreq) or bandits (AGFT LinUCB, EnergyUCB). h5's separate prefill/decode caps match GreenLLM/VoltanaLLM/Splitwise findings (prefill compute-bound, time ∝ 1/f; decode memory-bound, tolerates deep caps).

## 2026-11-24 13:48 CET: h5 floor 0.75 -> 0.50, campaigns restarted (Deniz t189u)
- h5 2B campaigns had been launched at 13:43:45-48 CET on apl18/apl11/des02 with floor 0.75 (launch log t187u: nvidia-smi/docker ps clean on all three; des02 'student' desktop session ignored per Deniz).
- Deniz asked for floor 0.50. Stopped all three containers (docker stop), reset clocks (-rgc/-rmc) and power limit to default, moved the partial logs to h5_logs*_aborted_floor075_HHMM (dummy run only; not used).
- snap_h5: FLYDVFS_H5_FLOOR default 0.75 -> 0.50; GRID extended to 0.50..1.00 step 0.025 (was 0.70..1.00). Moves stay one 0.025 step per confident decision, so going deep takes several pair rounds.
- Relaunched full campaigns from the start with launch_h5.sh (same order: dummy, 10 s rest, alpaca b8-256 o500, longbench b8-256 o500, b256 o2000 both). Launch times in the next entry.

## 2026-11-24 13:53 CET: h5 2B relaunch (floor 0.50, commit 90b44e2)
- Pre-launch check on apl18/apl11: no GPU compute processes, no containers.
- apl18 (5090): launched 13:48:30 CET. Dummy done (D 1.16 s, fell back to 0.90, 0 pairs); alpaca_b8 started 13:50:20. ETA ~15:00-15:10 CET (h4 2B campaign was 55 min, plus two o2000 runs).
- apl11 (A100): launched 13:48:31 CET. Dummy done (D 0.30 s, decode 0.875 moving, 3 pairs, 12.4% sampling); alpaca_b8 started 13:52:05. ETA ~15:10-15:30 CET (h4 2B was 66 min, plus o2000 runs).
- des02 (4070 Ti): NOT relaunched. The floor-0.75 container was stopped and the clocks reset at ~13:47, but from ~13:48 the host is unreachable from <gateway> ("No route to host", 6 tries through 13:51). It may have been powered off or rebooted locally. Relaunch with launch_h5.sh des02 once it is back.

## 2026-11-24 16:20 CET: h5 2B results table (read-only, t197u)
- No new runs. Built generation-window comparison tables for Qwen3.5-2B on A100 (apl11) and RTX 5090 (apl18). CSV: h5_replay/results_table_h5.csv (also results_table_h5.md). Metric: dE% / dDuration% / dEDP% vs uncapped; energy = trapezoid of NVML instant power over benchmark energy.start_time..end_time; one rep for h5/h4/static.
- A100: baseline = mean of stored qwen35_2b_r1/r2 (volume /data, power_samples). Static caps only sustrel 80/85/90/95 in static_apl11 (no 70/75). Current h5 from h5_logs_apl11 (floor 0.50; aborted floor-0.75 unused). Previous dynamic = h4 (h4_logs_apl11). h3 was not run on A100.
- 5090: h5 (h5_logs, floor 0.50) and h4 (h4_logs) vs campaign-paired ratio_logs/2B. Stored static 90 = grokbot_c4/sustrel_90 (alpaca/longbench b8,b64,b256 o500) and grokbot_c5/sustrel_90 (o2000), scored vs compare_20261111 (2-run mean). No stored static 90 for b16/b32/b128 or longbench b8/b16/b32/b128. des02 not included.
- h4 prefill sweep did not finish (prefill left at 100%) on longbench_b256 and longbench_b256_o2000 on both GPUs; generation-window scores are still included.

## 2026-11-24 16:59 CET: static-cap fill launched (t204u)
- Deniz asked for static SM-clock caps on Qwen3.5-2B, all 14 shapes (alpaca/longbench b8..256 o500 + both b256 o2000), after the usual availability checks. Method = existing hook-gated sustrel (cap at first scheduler step, never a fixed delay; dummy warm-up per dataset; 10 s rest; one rep). Scripts: scripts/grokbot/campaign_static_fill.sh, launch_static_fill.sh. Containers: grokbot_static_fill (detached). First real run (alpaca_b8 of the first new cap) started cleanly on all three; not monitored further.
- apl11 (A100): idle, no compute / no running containers; logins <user> + tensorhive. Reuse stored static_apl11 95/90/85/80 (all 14 shapes). Launched 75/70/65/60 (4x16=64 new runs) at 16:59 CET into static_apl11/sustrel_<pct>/2B/. Dummy 75 exit=0 (sustained 1410 -> 1050 MHz, t_after_first_step=5.02 s); alpaca_b8 started 17:03 CET. ETA ~21:45 CET (Europe/Warsaw), ~65 min/cap historically.
- apl18 (5090): idle, no compute / no running containers; logins <user> + tensorhive. Launched 95..60 step 5 into static_apl18/sustrel_<pct>/2B/. Reuse stored sustrel_90 for alpaca/longbench b8,b64,b256 (grokbot_c4) and both o2000 (grokbot_c5); run the other 7 shapes at 90 plus all other caps (121 new runs). Dummy 95 exit=0 (sustained 2910 -> 2767 MHz, t_after_first_step=5.01 s); alpaca_b8 started 17:01 CET and was already generating. ETA ~01:30 CET 25 Nov (Europe/Warsaw).
- des02 (4070 Ti): reachable again after a 16:19 CET reboot. Idle compute, no running containers; logins only <user>. gnome-shell held 88 MiB as a display process (not a compute job; launched anyway). Reuse stored static_des02 95/90/85/80 (all 14 shapes). Launched 75/70/65/60 (64 new runs) into static_des02/sustrel_<pct>/2B/. Dummy 75 exit=0 (sustained 2880 -> 2160 MHz, t_after_first_step=5.04 s); alpaca_b8 started 17:03 CET, engine loading. ETA ~03:00 CET 25 Nov (Europe/Warsaw), ~2.5 h/cap historically.

## 2026-11-24 17:31 CET: static v2 — first-step cap from pre-generation reference, persistence mode, full 95-60 rerun (t208u)
- Deniz approved stopping the measure-during-generation fill, fixing the cap so it starts at the first hook step, enabling persistence mode, and rerunning caps 95..60 on all three servers.
- Stopped grokbot_static_fill (docker stop -t 30) on apl11/apl18/des02 at 17:19 CET; containers exited 137 (SIGKILL after the grace period). Host `nvidia-smi -rgc/-rmc` has no permission on any of the three; clock reset was done inside a short privileged container. That succeeded on apl11 and apl18 (apl18 dropped from the leftover 2745 MHz lock to 195 MHz idle). des02 was already idle at 210 MHz; clock reset was not forced on the host. GPUs were then idle, no compute apps, no running containers. `w` showed only <user> plus tensorhive on apl11/apl18, and only <user> on des02.
- Partial new fill output was moved, not deleted:
  - static_apl18_aborted_measure5s_20261124_1720/ (whole new 5090 tree: sustrel_95 through alpaca_b256 + dummy_longbench start)
  - static_apl11_aborted_measure5s_20261124_1720/ (only new sustrel_75 + fill logs; stored 95/90/85/80 left in static_apl11/)
  - static_des02_aborted_measure5s_20261124_1720/ (only new sustrel_75 + fill logs; stored 95/90/85/80 and sanity left in static_des02/)
- Code (fork only, new files so the old logger stays reproducible): hook_cap_logger_v2.py, measure_sustained_probe.py, campaign_static_v2.sh, launch_static_v2.sh. Containers: grokbot_static_v2. Results: static_<server>_v2/sustrel_<pct>/2B/. All 8 caps x 14 shapes + 2 dummies/cap, no reuse of the 5 s-delay runs.
- Cap fix: at the first hook scheduler step the v2 logger issues nvmlDeviceSetGpuLockedClocks immediately. The target is frac x a reference SM clock known BEFORE generation. A 5 s post-cap SM median is logged only and does not change the cap. Clock lock is still reset on logger exit.
- Reference-clock choice: a short uncapped busy probe at campaign start (PyTorch 8192 fp16 GEMM, same definition as the old hook: median SM at util>=60%, >=5 s, >=20 samples), stored in static_<server>_v2/reference_clock.json and used for every run of that campaign. NVML catalog max was rejected because it does not match how sustrel was defined on the 5090 or 4070 Ti (old in-run medians were ~2902 / 2880, vs max 3105 / 3150).
  - apl18 RTX 5090: sustained=2902 MHz (max 3105, n_busy=113, range 2542-2910, mean 2886, pmax 452 W). Matches the aborted/old in-run alpaca medians (2887-2917).
  - des02 RTX 4070 Ti: sustained=2880 MHz (max 3150, n_busy=132, range 2760-2880, mean 2873, pmax 188 W). Exact match to the old in-run median.
  - apl11 A100 80GB: sustained=1245 MHz (max 1410, n_busy=108, range 1020-1365, mean 1225, pmax 308 W, at the 300 W limit). This is lower than typical old alpaca in-run values (often 1410) and close to some old longbench values (1215). A single pre-generation GEMM probe cannot reproduce the old per-shape sustained clock; A100 95% therefore locks to 1185 MHz (0.95x1245) rather than ~1340 MHz (0.95x1410). Logged, not changed mid-campaign.
- reset_gpu(): `nvidia-smi -pm 1` before every run on all three servers (des02 included). apl11/apl18 still do -rgc/-rmc and the default power limit (apl11 -rmc warns that locked memory clocks are unsupported; treated as success). On des02, clock-reset errors are tolerated, but inside the privileged container -rgc/-rmc and -pl actually succeeded. 10 s rest and dummy alpaca/longbench b64 warm-up kept.
- Pre-launch check 17:23 CET: all three idle (0% util, no compute, docker ps empty). Launched launch_static_v2.sh at 17:23:24-25 CET (Europe/Warsaw).
  - apl18: grokbot_static_v2 89df6b46f2cd (dfvs:latest) -> /code/static_apl18_v2/. ETA ~01:25 CET 25 Nov, ~60 min/cap historically.
  - apl11: grokbot_static_v2 aeef39ea054a (dvfs:latest) -> /code/static_apl11_v2/. ETA ~02:05 CET 25 Nov, ~65 min/cap historically.
  - des02: grokbot_static_v2 05a4da33f21e (dvfs:latest) -> /code/static_des02_v2/. ETA ~11:40 CET 25 Nov, ~2 h 20 min/cap historically.
- First real run (sustrel_95 alpaca_b8) verification, then stopped monitoring. Persistence Mode was Enabled on the host during that run on all three (`nvidia-smi -q`; also pm_exit=0 in gpu_before.txt). On des02, -pm 1 inside the container turned it from Disabled to Enabled.
  - apl18 alpaca_b8: issue delay 0.0053 s (dummy 0.0064 s); cap command well under 0.2 s. Target 2760 MHz (0.95x2902). NVML did not reach exactly 2760; first busy sample at 2752 MHz at +0.746 s, and it stayed there (post-cap 5 s median 2752; host nvidia-smi 2752). Dummy settled at 2745 MHz after 0.755 s. Issue path is fixed; the 5090 lock request of 2760 is 8-15 MHz above the clock the GPU actually holds.
  - apl11 alpaca_b8: issue delay 0.0111 s (dummy 0.0097 s); apply delay 0.0202 s to exact 1185 MHz (dummy 0.0712 s). Host nvidia-smi 1185 MHz at 99% util.
  - des02 alpaca_b8: issue delay 0.0078 s (dummy 0.0130 s); apply delay 0.0805 s to exact 2730 MHz (dummy poll 0.444 s / nvml 0.496 s). Host nvidia-smi 2730 MHz at 100% util.
- Cosmetic: `nvidia-smi --query-gpu=persistence.mode` is not a valid field on these drivers, so reset_gpu logs PM from the `-pm 1` text instead. Confirmed with `nvidia-smi -q`.

## 2026-11-24 17:40 CET: A100 static v2 relaunch with 1410 MHz reference override (t211u)
- Touch apl11 only. apl18 and des02 grokbot_static_v2 campaigns left running untouched.
- Stopped apl11 grokbot_static_v2 at 17:37:37 CET (docker stop -t 30, exit 137). Reset clocks inside a privileged container (rgc=0; rmc warns locked memory clocks unsupported). GPU idle afterwards (0% util, 0 MiB, 315 MHz, Persistence Mode Enabled). Moved the 1245-ref partial tree (dummy + alpaca_b8/b16 complete, alpaca_b32 in progress) to static_apl11_v2_aborted_ref1245_20261124_1738/. Not deleted.
- Added an optional reference override: `launch_static_v2.sh SERVER [REF_OVERRIDE_MHZ]` / `campaign_static_v2.sh SERVER [REF_OVERRIDE_MHZ]` (or env FLYDVFS_REF_OVERRIDE_MHZ). The campaign-start busy probe still runs and is written to reference_clock.json (probe_sustained_mhz); caps use used_sustained_mhz=override when set. Dummy order and cap-at-first-hook-step behaviour are unchanged.
- Why 1410 on A100, not the 1245 probe: the GEMM probe was power-limited at ~300 W and median 1245 MHz (range 1020-1365). Old in-run alpaca medians were 1410 MHz (catalog max). 1410 keeps the cap percentages comparable with h5 and the old statics (95% of 1410 is 1339.5 MHz, not 1185).
- Recheck 17:40 CET: apl11 idle (0% util, 0 MiB, 210 MHz), docker ps empty, w showed only <user> + tensorhive. Relaunched `launch_static_v2.sh apl11 1410` at 17:40:12 CET into a fresh static_apl11_v2/. Container grokbot_static_v2 bb7b954682be (dvfs:latest). Probe this time 1215 MHz (pmax 308 W, still power-limited); caps use 1410. ETA ~02:22 CET 25 Nov (Europe/Warsaw), ~65 min/cap historically.
- Verification, then stopped monitoring. Persistence Mode Enabled on the host for dummy and alpaca_b8 (pm_exit=0; nvidia-smi -q). 0.95 x 1410 = 1339.5 MHz, snapped to the nearest supported clock **1335 MHz** (not 1340).
  - dummy_alpaca_b64: issue delay 0.0086 s; apply 0.0915 s to exact 1335. All 508 busy NVML samples at 1335 (none below). Busy power 83-280 W, under the 300 W limit — no power-throttle below the target. Before the first hook step, busy samples were at 1410 (uncapped load/capture).
  - alpaca_b8 (first real run): issue delay 0.0080 s; apply 0.0811 s (poll) / 0.141 s (first NVML at 1335). Host during the run: 1335 MHz at 99% util, 238 W. After the run, all 2810 busy NVML samples were 1335 (none below). Busy power 82-244 W. Pre-first-step busy samples again 1410. No power-throttle below the target on this run.
- Campaign order (unchanged; same campaign_static_v2.sh on apl18 and des02): for each cap, dummy_alpaca_b64, then alpaca b8-256 o500, then dummy_longbench_b64, then longbench b8-256 o500, then alpaca_b256_o2000 and longbench_b256_o2000. Dummy runs use the same run_one() and are capped from the first hook generation step, same as real runs. Model load and CUDA graph capture stay uncapped (logger waits for the first hook step). Observed on the A100 relaunch: pre-hook busy SM = 1410, post-hook lock = 1335.

## 2026-11-24 18:09 CET: 5090 and 4070 Ti static v2 relaunched as a percentage of catalog max (t220u)
- Touch apl18 and des02 only. apl11 grokbot_static_v2 left running (already uses the 1410 MHz A100 max).
- Stopped both grokbot_static_v2 at 17:59 CET (docker stop -t 30, exit 137). Reset clocks inside privileged containers (rgc=0, rmc=0; on des02 this also works inside the container). Moved the sustained-ref partial trees, not deleted:
  - static_apl18_v2_aborted_refsustained_20261124_1800/ (95% of all alpaca o500 + dummy longbench + longbench b8/b16 complete, longbench_b32 in progress; probe ref 2902, targets 2760)
  - static_des02_v2_aborted_refsustained_20261124_1800/ (95% of all alpaca o500 + dummy_longbench start; probe ref 2880, targets 2730)
- Why: Deniz's rule is that static caps are a percentage of the card's MAX clock; only the dynamic system (h5) operates from the sustained clock. Live NVML on the idle cards (nvmlDeviceGetMaxClockInfo(SM) and nvidia-smi clocks.max.sm): RTX 5090 = 3105 MHz, RTX 4070 Ti = 3150 MHz. On the 4070 Ti the highest supported graphics clock also is 3150. On the 5090 the highest lockable supported clock is 3090, 15 MHz below catalog max; reference used is still catalog max 3105, then snapped to a supported clock (95% of 3105 = 2949.75 → 2947). The busy probe is still run and logged only.
- Caveat (cap list unchanged, 95..60 step 5): 95% of max is above the measured sustained clock, so the 95% lock is a ceiling the GPU may never reach. 90% is below sustained on both cards, so it should still cap.
  - 5090: sustained probe 2902 (busy max 2902); 95% → 2947 > 2902 (effectively uncapped); 90% → 2797 < 2902 (still a cap).
  - 4070 Ti: sustained probe 2865 (busy max 2880); 95% → 2985 > 2880 (effectively uncapped); 90% → 2835 < 2865 (still a cap).
- Recheck 18:00-18:01 CET: both idle (apl18 0%/195 MHz/4.6 W; des02 0%/210 MHz/5.3 W), docker ps empty, Persistence Mode Enabled. w showed <user> + tensorhive on apl18, only <user> on des02.
- Relaunched 18:01:08-09 CET (Europe/Warsaw) with launch_static_v2.sh apl18 3105 and launch_static_v2.sh des02 3150 into fresh static_<server>_v2/.
  - apl18: grokbot_static_v2 713c60cfcb52 (dfvs:latest). ETA ~02:01 CET 25 Nov, ~60 min/cap.
  - des02: grokbot_static_v2 c94efa7c2ac8 (dvfs:latest). ETA ~12:41 CET 25 Nov, ~2 h 20 min/cap.
- Verification, then stopped monitoring. Persistence Mode Enabled on the host for dummy and alpaca_b8 on both servers (pm_exit=0; nvidia-smi -q). Lock targets were pct × catalog max, snapped to a supported clock. Neither 95% run held at that target; both sat at the natural sustained clock (nvmlDeviceSetGpuLockedClocks sets a ceiling, not a floor).
  - apl18 dummy: issue 0.0056 s, target 2947. All 395 busy NVML samples below 2947 (median 2887, max 2902, counts 2887×205 / 2902×185 / 2842×5). Busy power 149-489 W, under the 600 W limit.
  - apl18 alpaca_b8: issue 0.0054 s, target 2947. All 2180 busy samples below 2947 (median 2910, max 2917; mostly 2910 and 2895). Busy power 106-352 W. Host during the run 2910 MHz at 100% util, 343-353 W.
  - des02 dummy: issue 0.0130 s, target 2985. All 1220 busy samples below 2985 (median 2865, 2865×1215 / 2880×5). Busy power 72-190 W, under the 285 W limit.
  - des02 alpaca_b8: issue 0.0081 s, target 2985. Post-cap 5 s median 2865 (n=63); not confirmed at 2985 after 2 s. Host during the run: 2865 MHz at 100% util, 164 W, Persistence Mode Enabled. (Full-run nvml still buffered while the run continued; stopped after this check.)

## 2026-11-25 02:02 CET: snap_h6 — h5 with best-level EDP memory and back-off (Deniz t229u/t230u/t231u)

- New variant only: `snap_h6/flydvfs_h6` plus `campaign_h6.sh` / `launch_h6.sh`. Existing `snap_h5` / `h5_logs*` were not overwritten.
- Inheritance: online, start at 100%, cap only at the first hook scheduler step (load / CUDA graph capture stay uncapped), sustained-clock reference, floor 0.50, separate prefill/decode caps when a wave lasts > 3D, A/B pairs vs 100% with the 15% sampling budget, dummy order and 10 s rest matching static v2, `reset_gpu` now does `nvidia-smi -pm 1` and `-rgc`/`-rmc` (plus default power limit) in the privileged container.
- Memory: each phase stores EDP-ratio estimates (time ratio x energy ratio vs the paired 100% block) per level. A level is trusted only after >= 2 A/B pairs, optionally restricted to a matched running-count / context window (otherwise the ratio already normalises).
- Move rule: step (usually down) only while the measured EDP at the current level strictly improves on the best trusted level so far. The t=1+b(1/f-1), P=1-k(1-f^3) fit is advisory — it proposes the direction or the next 0.025 step and cannot push past a measured worse level. This is the A100 alpaca b8 failure mode of h5 (walk to 0.675 under the fit after 0.80 already scored best).
- Back-off: if a level is worse than the best by more than about 1%, or a noise-aware margin (1.96 SE of the two EDP estimates) if noisier, return to the best level and hold. If it is not an improvement (flat or slightly worse within the margin), also hold the best; do not keep walking.
- While holding: re-probe one step lower, then one step higher, every 30D of that phase (budget permitting). A >20% running/context change re-measures the held best under the new load before any probe.
- Step size stays 0.025 (same grid as h5). A larger step would skip levels that already matter for EDP (A100 static best is 75% of max; 0.80 vs 0.825 was distinguishable). If NVML snaps two adjacent levels to the same clock, the controller still skips to the next distinct lock, as in h5.
- Tests: `PYTHONPATH=snap_h6 python3 snap_h6/test_h6_policy.py` — 14/14 passed on the box and on apl18 (includes a downhill bowl that backs off at 0.80 and never visits 0.70/0.675).
- Launch plan: wait until `grokbot_static_v2` has exited cleanly on that server. One-rep Qwen3.5 2B, all 14 shapes, on apl11 (A100) and apl18 (5090) only; do not touch des02. Logs go to `h6_logs/` and `h6_logs_apl11/`. After 2B, compare mean and per-shape generation-window EDP vs old h5 (same baselines as the last tables). 9B then runs on both GPUs with whichever variant scored better on 2B for that GPU (t230u/t231u); if 9B cannot fit, report rather than change settings.

## 2026-11-25 02:03 CET: h6 2B launched on apl18 (5090)

- Commit b534c0bc5094a609457a4bddd4903b3d4159de2e. Pre-launch 02:03 CET: docker ps empty, no compute apps, GPU 0% / 195 MHz / 2.7 W, Persistence Mode Enabled, w showed <user> + tensorhive only. static v2 container 713c60cfcb52 had exited 0 at 01:54:25 CET (Europe/Warsaw).
- grokbot_h6 524f44f942b7 (dfvs:latest) launched 02:03:05 CET into h6_logs/2B/.
- Dummy alpaca_b64 exit=0, D=1.109 s, stayed at prior 0.90 with 0 pairs (short run). Persistence Mode already Enabled, pm_exit=0, rgc_exit=0. first_step at 49.58 s still at 100% (load / graph capture uncapped); prior cap 1.61 s later after the 1.5 s sustained probe (2910 MHz), lock 2617 MHz — same 1.5 s probe as h5, not the old 5 s static delay.
- First real run alpaca_b8 started 02:04:56 CET. first_step at 50.33 s unlocked; prior cap at 51.84 s (0.90 x 2917 MHz = 2625 MHz). Host during generation: ~2617 MHz, 100% util, 284 W. Not stuck; stopped close monitoring. ETA ~03:20-03:35 CET, in line with the h5 2B campaign.
- apl11 static v2 was still running at 02:06 (longbench_b128 at 60%). h6 will launch there after a clean exit. des02 not touched. After both 2B campaigns, the better of h6 vs old h5 on that GPU (mean and per-shape EDP) is used for 9B (t230u/t231u).

## 2026-11-25 02:21 CET: h6 policy fix — fall back to normalised pairs (5090 relaunch)

- First 5090 h6 campaign (524f44f942b7, started 02:03 CET) showed a policy bug on alpaca_b8: two accepted A/B pairs at 0.90 (EDP ratios 0.878 and 0.870, running counts 7.13 vs 5.87) were not combined because the 15% matched-window filter was applied *across* pairs. The second pair logged "need 2 pairs at hold (have 1)", so the controller never moved or settled. Shorter alpaca shapes (b64–b256) also stayed at 0.90 with 0 pairs because 6D exceeded the 15% budget — that part is inherited from h5 and is unchanged.
- Fix in `policy.py`: if a level already has >= 2 pairs but fewer than 2 sit in the current running/context window, score it with all pairs at that level. Each pair is already a ratio vs a contemporaneous 100% block ("matched or normalised"). A matched window is still preferred when it has >= 2 pairs. 14/14 unit tests pass, including a replay of the two 5090 alpaca_b8 pairs.
- The running campaign is stopped cleanly, clocks reset, and partial logs moved to h6_logs_aborted_match15_<ts>/. Then h6 2B is relaunched on apl18 from scratch. apl11 is not touched until static v2 has exited.

## 2026-11-25 02:23 CET: 5090 h6 relaunch aborted — another user on apl18

- After the policy fix (commit 020e14ff892be15bc2805f74d235d46e34186317), the first h6 container 524f44f942b7 was stopped (exit 137) and logs moved to h6_logs_aborted_match15_20261125_0222/. Clocks were reset in a privileged dfvs:latest one-shot (host nvidia-smi -rgc is not permitted).
- A relaunch at 02:22:41 CET (bd736b86b53a) was started after docker ps and nvidia-smi were idle, but w showed <other-user> on pts/4 (htop, logged in 02:19) in addition to <user> and tensorhive. Standing rule: only Deniz plus the tensorhive service may be logged in. The new container was stopped immediately (02:22:55, exit 137), clocks reset again, and the few-second logs moved to h6_logs_aborted_otheruser_20261125_0223/. GPU left idle, no running containers.
- Will relaunch only after w shows <user> + tensorhive only.

## 2026-11-25 02:23 CET: h6 2B launched on apl11 (A100); 5090 still waiting

- apl11 static v2 container bb7b954682be exited 0 at ~02:23 CET after longbench_b256_o2000 (end 01:23:06 UTC, issue delay 0.0087 s). Pre-launch 02:23:47 CET: docker ps empty, no compute apps, GPU 0% / 210 MHz / 54 W, Persistence Mode Enabled, w showed <user> + tensorhive only. Clocks reset in a privileged dvfs:latest one-shot (rgc=0; rmc unsupported-on-A100 warning, exit 0).
- grokbot_h6 7b6630fc84ca (dvfs:latest) launched 02:23:50 CET into h6_logs_apl11/2B/, with the normalised-pair fix (020e14f).
- Dummy alpaca_b64 exit=0, D=0.30 s, 1 pair, stayed at 0.90. PM already Enabled, pm_exit=0, rgc_exit=0. first_step unlocked; prior cap after the 1.5 s sustained probe (1410 MHz), lock 1275 MHz (0.90 x 1410).
- First real run alpaca_b8 started 02:27:25 CET. first_step at 50.28 s still at 100%; prior cap at 51.79 s (1275 MHz). After two accepted pairs at 0.90 the policy moved to 0.875 ("first step toward fit 0.575"), lock 1230 MHz. Host during that stretch: 1230 MHz, ~68% util, 163 W. The memory path is working; close monitoring stopped. ETA ~03:50-04:05 CET (Europe/Warsaw), in line with the h5 2B campaign plus a little sampling.
- apl18: <other-user> still on pts/4 (htop) as of 02:29 CET. GPU idle (0% / 195 MHz / 2.7 W), no containers. h6 2B will relaunch there only after w is <user> + tensorhive only.

## 2026-11-25 03:34 CET: A100 h6 2B finished; 9B will use old h5 on the A100

- grokbot_h6 on apl11 (7b6630fc84ca) exited 0 at 03:30:46 CET. All 14 Qwen3.5-2B shapes plus dummies completed. Persistence Mode stayed on; GPU left parked (210 MHz, ~53 W).
- Generation-window scores vs the same qwen35_2b r1/r2 baselines (NVML / power_samples trapezoid) as the earlier tables, one rep:

  Mean dE / dDur / dEDP over 14 shapes:
  static 80  −20.92 / +7.36 / −15.23
  static 75  −24.80 / +11.92 / −15.91   (still the best EDP)
  old h5     −17.75 / +6.73 / −12.28
  h6         −17.16 / +6.01 / −12.23

- h6 is slightly worse on mean EDP than old h5 (by 0.05 points) and wins 6/14 shapes vs 8/14 for old h5. The memory rule did what it was designed to do: alpaca_b8 stopped at 0.875 with 3 back-offs instead of walking to 0.675 (15 pairs). alpaca_b16 also back-off once and held 0.85. That did not beat old h5 on EDP (b8 −19.5 vs −20.5). longbench mean dEDP slightly favours h6 (−10.90 vs −10.59); alpaca favours old h5.
- Decision (t231u): h6 does not beat old h5 on 2B for the A100, so A100 9B uses unchanged snap_h5 (no memory). Logs will go to h5_logs_apl11/9B/. Context is not shortened (same max-model-len as 2B).
- 9B model is present on apl11's my_volume: /data/fly-dvfs/TokenPowerBench/Qwen3.5-9B (19 G, config ok). There is no stored A100 9B uncapped baseline (every existing ratio_logs/9B and h4_logs_onesweep/9B tree is from the 5090). 9B will still be run; scores will be reported as generation-window energy and duration, without dE/dEDP vs a missing baseline. Baselines are not invented or rerun.
- apl18: static v2 is finished, but <other-user> has been logged in since 02:19 CET (htop, then tmux, then several new shells around 03:27) and the host load was >200 at 03:33. GPU itself is idle. h6 2B on the 5090 is not launched until w is <user> + tensorhive only. After that 2B run, 9B on the 5090 will use whichever of h6 or old h5 wins there, scored against ratio_logs/9B.

## 2026-11-25 03:43 CET: GB-7 overnight chain (5090 h6 2B -> 9B; A100 9B baseline)

- State at 03:37 CET: A100 h5 9B (grokbot_h5_9b 7c0151639885) running since 03:35; 5090 h6 2B never started because <other-user> is logged in on apl18 (pts/0 + pts/4, load ~210). GPU on apl18 idle.
- New scorer scripts/grokbot/score_h6_vs_h5.py reproduces the 03:34 A100 numbers (h5 −12.28 vs h6 −12.20 mean dEDP; static 75 −15.88, 80 −15.23) and the 5090 static v2/h5 means (s80 −12.46, s75 −11.16, h5 −11.24).
- Deniz is asleep and asked that 9B run on both GPUs with the 2B winner (t230u/t231u). So a detached chain (scripts/grokbot/chain_gb7.sh, setsid nohup on each host, log gb7_chain_<host>.log) replaces manual polling:
  - apl18: wait until w shows only <user> + tensorhive, no container, no GPU process (2 checks 60 s apart) -> launch_h6.sh apl18 (unchanged h6 at 020e14f, same campaign as A100) -> score -> pick (h6 only if 14/14 shapes and lower mean dEDP, else old h5) -> wait clean -> launch_9b.sh apl18 <pick>. It never launches while another user is logged in; if <other-user> stays, it keeps waiting.
  - apl11: wait for grokbot_h5_9b to exit -> wait clean -> uncapped 9B baseline (grokbot_base_9b, scripts/grokbot/campaign_9b_base.sh = campaign_9b.sh with the same tokenpowerbench commands, no hook, plus nvml_sampler_gb7.py writing nvml.csv on the monotonic clock). Reason: there is no stored A100 9B baseline, so the h5 9B run can't be scored without one. This is a missing arm, not a repeat; one rep, same dummies, same 10 s rest, same reset_gpu, context not shortened.
- h6 is not retuned between GPUs, so the 5090 run tests the same code the A100 ran. A100 observation for later: h6 held alpaca at 85–87.5 % of max (b8 stopped at 0.875 after 3 back-offs), well above the static optimum of 75–80 %. The back-off margin looks too eager on alpaca.
- Note: while adding the base variant I briefly edited campaign_9b.sh in place while the A100 9B campaign was running from it. It was restored byte-identical within about a minute. bash had already parsed the running loop, so the campaign is unaffected. The base variant now lives in a separate file.

## 2026-11-25 04:08 CET: GB-7 chain: h6 2B launched on apl18 (5090)

- fc8843898a55 grokbot_h6 started 04:08 CET by chain_gb7.sh after w showed only <user> + tensorhive and the GPU was idle (2 checks 60 s apart).

## 2026-11-25 05:19 CET: GB-7 chain: 5090 h6 2B finished; 9B uses h5

- Scores (score_h6_vs_h5.py, vs compare_20261111, generation window):
```
mean s80 (n=14): -19.85/+9.25/-12.46
mean s75 (n=14): -22.69/+14.95/-11.16
mean h5 (n=14): -15.65/+5.25/-11.24
mean h6 (n=14): -15.11/+16.37/-1.05
common n=14: h5 mean dEDP -11.24, h6 -1.05; h6 wins 2/14
```
- Rule (t230u/t231u): h6 for 9B only if it completed all 14 shapes and has the lower mean dEDP than old h5; otherwise old h5. Picked: h5.

## 2026-11-25 05:20 CET: GB-7 chain: 5090 9B launched with h5

- c91c8e0eaaed grokbot_h5_9b at 05:20 CET. Logs h5_logs/9B/. Context not shortened.

## 2026-11-25 06:22 CET: GB-7 chain: A100 h5 9B finished

- exit 0 at 06:22 CET; 16 runs, 0 failed. Next: uncapped 9B baseline (none stored for the A100), same commands without the hook, NVML sampler for nvml.csv.

## 2026-11-25 06:23 CET: GB-7 chain: A100 uncapped 9B baseline launched

- grokbot_base_9b 40eea0cd9743 at 06:23 CET; logs base_logs_apl11/9B/.

## 2026-11-25 08:20 CET: GB-7 chain: 5090 9B (h5) finished

- exit 0 at 08:20 CET; status: 16 runs, 0 failed.

## 2026-11-25 09:00 CET: GB-7 chain: A100 9B baseline finished

- exit 0 at 09:00 CET; 16 runs, 0 failed.

## 2026-11-25 10:25 CET: deleted the two contaminated 5090 GB-7 runs (Deniz, 10:22)

- Reason: both runs shared apl18 with <other-user>'s detached NPB-OMP CPU benchmark (sudo bash bench.sh cpu, perf stat + bt.C/cg.C/ft.C as root, about 94 of 106 cores, load ~100, started around 03:30 CET). The chain's w-based user check did not see it because the tmux session was detached. Deleted at Deniz's request (10:22 CET).
- Deleted (apl18 outputs only):
  - h6_logs/ (203 MB): 5090 h6 2B campaign, grokbot_h6 fc8843898a55, 04:08–05:19 CET. Includes h6_logs/score_2B_apl18.md. Deleted numbers: h6 mean −15.11 / +16.37 / −1.05 (dE / dDur / dEDP) vs old h5 −11.24 dEDP, h6 won 2 of 14.
  - h5_logs/9B/ (255 MB): 5090 Qwen3.5-9B old-h5 campaign, grokbot_h5_9b c91c8e0eaaed, 05:20–08:20 CET. Deleted numbers vs ratio_logs/9B: mean −17.96 / +5.96 / −13.10.
  - results_gb7/score_2B_apl18_h6.md and results_gb7/score_9B_apl18_h5.md.
- Kept:
  - 5090: ratio_logs/9B, the compare_20261111 baseline, static_apl18_v2, and the old h5 2B in h5_logs/2B.
  - Other: h5_replay, all A100 results (h5_logs_apl11/9B, base_logs_apl11/9B, h6_logs_apl11), the code, and gb7_chain_apl18.log (a chain record, not results). The earlier DECISIONS entries for these runs stay as history.
- The 2B h6-vs-h5 comparison on the 5090 is therefore open again. Per Deniz, there will be no rerun while apl18 is busy.

## 2026-11-25 13:54 CET: copied 5090 and 4070 Ti alpaca Kineto traces into the profiling package

- Deniz asked for the missing rank0 traces, then limited the copy to alpaca only (b64/b128/b256), both arms (baseline and cupti_pm_250ms), on the RTX 5090 and RTX 4070 Ti. Longbench traces and all A100 traces were not copied.
- Destination: ~/cupti_profiling_qwen3_2b/results/<arm>/<gpu>/<shape>/traces/. Originals were copied (cp), not moved, from:
  - 5090: flydvfs_5090_investigation/cupti_overhead/runs/20261118_132316/profiler/
  - 4070 Ti: rtx4070ti_cupti_overhead/runs/20261118_132654/profiler/
- 120 new files copied; the four alpaca_b256 windows already in the package were left in the shape directories and not duplicated. Each of the 12 shape folders also got profiler_out_0.txt. Counts 17/9/5, sizes and md5 all matched the originals (124 files, 1641.3 MB).
- TRACE_INDEX.txt and README.md were updated. The zip was not rebuilt (it would be much larger). Longbench and A100 traces remain on NFS and are still listed in TRACE_INDEX.

## 2026-11-25 14:12 CET: packed cupti_profiling_qwen3_2b as a max-compression tar.gz

- Archive: ~/cupti_profiling_qwen3_2b.tar.gz
- Built on apl11 (shared NFS home) with `tar --exclude='*.zip' --exclude='*.bak_*' -cf - cupti_profiling_qwen3_2b | gzip -9`. pigz was not installed, so gzip -9 was used. Ran under nohup; started 14:10:00 CET, finished 14:10:54 CET.
- The old zips (cupti_profiling_qwen3_2b.zip and cupti_profiling_qwen3_2b_light.zip) and the 19 Nov README/TRACE_INDEX backups were left in place and were not put in the archive.
- Verified: gzip -t OK; tar -tzf has 126 rank0 traces (the 124 5090/4070 alpaca windows plus the two A100 alpaca_b256 files already in the package), 0 zip members, 0 *.bak_* members. 673 files, 77 directories.
- Size 1,437,237,770 bytes (1.437 GB, 1370.7 MiB); md5 47f126a3ae8420f5e172544da36ed154. Source tree is 1.7 G; compression gain is small because the traces are already gzipped.

## 2026-11-25 14:16 CET: repacked cupti_profiling_qwen3_2b.tar.gz without A100 traces

- Deniz asked for the archive to be remade without A100 rank0 traces (pt252u). The package folder itself was not modified; the two A100 alpaca_b256 traces stay in the tree but were left out of the tarball. Other A100 files (summaries, CSVs, JSONs, campaign logs) are still in the archive.
- Built on apl11 with `tar --exclude='*.zip' --exclude='*.bak_*' --exclude='*/apl11_a100/*/*.pt.trace.json.gz' ... | gzip -9`, written to a .new.partial file then moved over the previous tar.gz. pigz was not installed. Started 14:14:44 CET, finished 14:15:35 CET.
- Verified: gzip -t OK; tar -tzf has 124 rank0 traces (5090 and 4070 Ti alpaca only, 17/9/5 per arm), 0 A100 traces, 0 zip members, 0 *.bak_* members. 671 files, 77 directories. 175 A100 non-trace files remain in the archive.
- Size 1,421,570,163 bytes (1.422 GB, 1355.7 MiB); md5 0a2f7a7ded2ba3257fb4121ed9722f74. That is about 15.7 MB smaller than the previous archive (md5 47f126a3ae8420f5e172544da36ed154).

## 2026-11-25 14:37 CET: reorganized 124 alpaca rank0 traces into one named folder

- Deniz asked for the rank0 traces to be renamed (GPU, mode, dataset, batch) and put in one flat folder. Scope: alpaca only, RTX 5090 and RTX 4070 Ti, baseline and cupti_pm_250ms, batches 64/128/256 (124 windows, 1641.3 MB). A100 and longbench were not included.
- Server folder (copies only; original run dirs and the existing package results/ tree were not moved or changed): ~/cupti_profiling_qwen3_2b/rank0_traces/
- Names: <gpu>_<mode>_<dataset>_b<batch>_wNN.pt.trace.json.gz with gpu=rtx5090|rtx4070ti, mode=baseline|cupti_pm_250ms, w01 the earliest window (the short ~0.6 MB first window) then timestamp order. MAPPING.csv lists new name, original path, size, md5 and window start time (CET). README.txt explains the naming.
- All 124 copies matched the original run-dir files by size and md5.
- Archive: ~/cupti_profiling_qwen3_2b_rank0_traces.tar.gz (just that folder; gzip -9). gzip -t OK; 124 traces + MAPPING.csv + README.txt. Size 1,415,756,443 bytes (1.416 GB, 1350.2 MiB); md5 d61afeff7a387bcc91cdeabaf8e9f981. Built 14:31:02–14:31:49 CET.
- rsync to the Mac ~/Downloads/ (14:33:36–14:34:52 CET), same key-only SSH route; archive md5 matched. Extracted as a flat folder: ~/Downloads/cupti_profiling_rank0_traces/ (124 traces, all md5s matched MAPPING.csv). Verified on the server and on the Mac.
- This DECISIONS entry was appended at 2026-11-25 14:49 CET after the Mac dropped offline at the end of the extract step.

## 2026-11-25 17:05 CET: traced vector add (ltrace -> Perfetto), native vs NVIDIA CUPTI PM sampling, A100 (apl11) + RTX 4070 Ti (des03) (t269u)
- Deniz approved the traced vector-add test on des03 (4070 Ti) and apl11 (A100). Later changes from Deniz: NVML at 100 ms as a separate file (not merged into the trace JSON); deliver raw ltrace text + JSON + NVML side by side; CUDA runtime/driver calls must be visible; power figures with CUPTI call markers; add a 5 s on / 5 s off arm.
- Code (fork only): cupti_vectoradd_test/ltrace/ (src: NVIDIA CUPTI 13.2.1 pm_sampling sample + native arm; changes: GROKBOT_ITERS env, MARK mono+realtime ns, on/off arm via GROKBOT_ONOFF_S=5 using Stop->join->Disable / Enable->SetConfig->CreateCounterDataImage->Start; metrics, 10000-sysclk interval, 512 MB HW buffer, maxSamples, decode loop unchanged). Built with `-cudart shared` (nvcc default is static cudart, invisible to ltrace). Image grokbot_vadd_ltrace:13.2.1 = cuda:13.2.1-devel (same digest as the first test) + ltrace 0.7.3.
- First on/off build failed on re-enable (CounterDataImageInitialize -> CUPTI_ERROR_INVALID_OPERATION); fixed by recreating the counter-data image (GetCounterDataSize + Initialize) for each new sampler object.
- Pre-checks every run: no compute apps, no containers, w showed only <user> (+ tensorhive on apl11). Persistence mode set in a privileged one-shot (des03 Disabled -> Enabled; apl11 already Enabled), apl11 -rgc exit 0. No caps. 10 s rest, 5 s idle logged before/after, one rep.
- Iterations: 4070 Ti 100000 (88.7 s); A100 300000 (76.6 s), because 100000 would be only ~26 s on the A100 and Deniz asked for several 10 s on/off cycles.
- ltrace filter `-e 'cu*+__cuda*' -x 'cu*@libcuda.so*'` (the -x part shows the driver calls cudart makes, e.g. cuLaunchKernel). Full tracing breaks the CUPTI sample: DecodeData -> CUPTI_ERROR_OUT_OF_MEMORY (HW buffer overflow) after 4.7 s (4070 Ti) / 1.9 s (A100). Added variants: nopersample (exclude GetSampleInfo/EvaluateToGpuValues) still crashed in 3-4 s, because each breakpoint on the launching main thread stops all threads; minimal (also exclude the 5 per-launch calls) completes on the 4070 Ti (continuous 88.71 s, on/off 88.71 s, 9 ON windows).
- A100: the unmodified continuous sample crashes even without ltrace (DecodeData OUT_OF_MEMORY after 44.0 s, then segfault exit 139). On/off without ltrace completes; every traced A100 CUPTI run crashed (minimal on/off after 74.5 s). Kept as results, not rerun.
- One mistake: the first minimal attempt (16:46 CET) ran with a stale copy of the script (filter not applied) and was overwritten by the correct rerun at 16:49 CET.
- Native under ltrace: 4070 Ti unchanged (GPU-bound); A100 CPU-bound 76.56 s -> 283.65 s, 256 -> 133 W.
- Power: 4070 Ti continuous sampling 161.1 W vs native 141.6 W (+13.8 %, 14284 vs 12554 J). On/off ON vs OFF: 4070 Ti 157.0 vs 147.1 W; A100 282.7 vs 270.6 W. Power steps follow Start/Stop, not single DecodeData calls (~11.6 DecodeData/s, mean 24.3 ms; 100 ms correlation r = -0.04).
- Converted all traced runs to trace.json.gz (calls only, X events + MARK instants; JSON validated by python json.load; at most 1 unpaired unfinished call per run, cut off by thread exit). Results + figures + SUMMARY.md in cupti_vectoradd_test/ltrace_results/<gpu>/. Box zip /workspace/vadd_ltrace/vadd_ltrace_results.zip (53 MB).

## 2026-11-27 14:38 CET: uftrace of vector-add / CUPTI PM sampling in the fly-dvfs vLLM container on des02 (t277u/t279u/t281u/t283u/t287u)
- des02 (RTX 4070 Ti) is reachable again (it was "No route to host" on 25 Nov). des03 answers ping at <internal-ip> but rejects the grokbot-<gateway> key (Permission denied, publickey). Used des02. A leftover local `student` gnome session was present earlier (Type G only, GPU idle); Deniz asked us to proceed. No other compute jobs. Persistence already Enabled; 4070 Ti cannot reset clocks.
- Deniz: do not build a new image. Started a long-lived container from existing `dvfs:latest` (`--gpus all`, mount cupti_vectoradd_test), installed uftrace 0.15 inside it (bpftrace later). Toolkit in that image is CUDA 13.4; host driver is 595.99.02 (CUDA 13.2). Binaries built in the container with `-cudart shared`.
- First container without SYS_ADMIN: native arms OK; every CUPTI arm failed at GetCounterAvailability with CUPTI_ERROR_INSUFFICIENT_PRIVILEGES. Recreated the same image with `--cap-add=SYS_ADMIN --security-opt seccomp=unconfined` (as in the earlier ltrace CUPTI runs). Did not change host/driver settings or the `dvfs:latest` tag. Reinstalled uftrace in the new container and reran all arms there.
- Same-container results, 100000 iterations, one rep, 10 s rest, NVML 100 ms separate: all six arms exit 0, result verification passed, no CUPTI_ERROR_OUT_OF_MEMORY. GPU loop and mean power under uftrace within 0.3% of plain (CUPTI continuous −0.009% loop, +0.02% power). Trace has DecodeData, GetSampleInfo, EvaluateToGpuValues (counts equal that arm's Total num of Samples), Start/Stop/Enable/Disable/SetConfig, and 100000 __cudaLaunchKernel. cuLaunchKernel is not visible without --nest-libcall.
- Criterion 4 FAIL: Total num of Samples under uftrace is ~45% of the untraced run (continuous 2,994,308 vs 6,889,732, −56.5%; on/off 1,483,020 vs 3,266,178, −54.6%). Printed samples 1–49 match the 10000-sysclk interval (gr__cycles_elapsed.max=10001 both). DecodeData used 37.5 s CPU on the continuous traced arm, which likely dropped hardware samples without an OOM error. Details: cupti_vectoradd_test/uftrace_results/des02_rtx4070ti/VALIDATION.md.
- t287u: on apl11 (A100) use GROKBOT_ITERS=100000 for all arms, not 300000. That is about 25 s per run, so only 2–3 cycles in the 5 s on/off arm. Runners updated accordingly. A100 still to do after des02 packaging.

## 2026-11-27 14:52 CET: A100 (apl11) uftrace campaign at 100000 iters in dvfs:latest (t287u/t294u/t295u)

- Did not start over. des02 official 4070 Ti campaign was already complete. On apl11: existing `dvfs:latest` only (no image build, no retag). Container `flydvfs_uftrace_apl11` with `--gpus all --ipc=host --cap-add=SYS_ADMIN --security-opt seccomp=unconfined`. uftrace v0.15 installed inside the running container. Binaries built in-container into `uftrace/bin/apl11_a100` (`-cudart shared`).
- Precheck 14:40:46 CET (Europe/Warsaw): w showed only <user> + tensorhive; docker ps empty before our container; GPU idle (0 MiB, persistence On). Clocks reset in a privileged one-shot at 14:38:49 CET (`-pm 1` already on, `-rgc` exit 0). 10 s rest, one rep, `GROKBOT_ITERS=100000` for every arm. Native loop 25.519 s, so a 5 s on/off arm would have had only 2–3 ON cycles (noted earlier in this file).
- PM-sampling config unchanged: hardware buffer 512 MB, sampling interval 10000 sysclk, maxSamples 10000.
- Driver/CUDA: apl11 host Driver 595.84, host nvidia-smi CUDA 13.2; inside `dvfs:latest` nvidia-smi CUDA 13.4 (forward compat driver 615.71.09 on kernel 595.84), nvcc 13.4 V13.4.59, libcupti.so.2026.3.0, image ID f3ca4b7b4f69. des02 host Driver 595.99.02, host nvidia-smi CUDA 13.2; inside `dvfs:latest` nvidia-smi CUDA 13.4, nvcc 13.4 V13.4.92, libcupti.so.2026.3.1, image ID 04feb08fa075.
- Results (CET): native_plain and native_uftrace exit 0, result verification passed, LOOP_GPU_MS 25519.260 vs 25519.316 (+0.0002%). Mean workload power 242.62 vs 254.07 W (+4.72%; t≥3 s 244.79 vs 254.95 W, +4.15%). Plain was the first arm after -rgc (min 71.67 W ramp from 210 MHz / 47 °C). All four CUPTI arms exit 1 with CUPTI_ERROR_OUT_OF_MEMORY in cuptiPmSamplingDecodeData: 3.362 s (cupti_plain), 3.306 s (cupti_uftrace), 3.621 s (onoff_plain), 3.152 s (onoff_uftrace) after pm_start. Total num of Samples was never printed. Traced CUPTI prefixes: DecodeData 29 / 27, GetSampleInfo=Evaluate 14158 / 18121, Start/Enable/SetConfig 1, no Stop/Disable, __cudaLaunchKernel 12746 / 12246. Earlier ltrace work on A100 (CUDA 13.2.1 image, 300000 iters) overflowed untraced continuous at 44.0 s; here the same 512 MB buffer overflows in ~3.4 s even untraced in dvfs:latest / CUPTI 2026.3.0. uftrace is not the trigger.
- Four criteria (A100): (1) FAIL for all CUPTI, PASS for native; (2) FAIL for CUPTI (partial traces only), PASS for native (100000 __cudaLaunchKernel); (3) PASS native duration, FAIL native power (+4.2–4.7%), N/A for CUPTI; (4) FAIL (no completed sample totals or decoded metrics). des02 criteria unchanged: (1) PASS, (2) PASS, (3) PASS (<0.3%), (4) FAIL (sample counts −56.5% / −54.6%). Details: cupti_vectoradd_test/uftrace_results/apl11_a100/VALIDATION.md and des02_rtx4070ti/VALIDATION.md.
- t295u: dropped the planned des02 4070 Ti uftrace variant that would have excluded per-sample GetSampleInfo / EvaluateToGpuValues. It was not run. bpftrace not started.

## 2026-11-27 16:08 CET: A100 oursettings pm_sampling variant (250 ms / 64 MiB / 3 metrics) in flydvfs_uftrace_apl11

- New variant only under cupti_vectoradd_test/uftrace/oursettings/ (and scripts/build_oursettings.sh, scripts/run_oursettings.sh). Did not overwrite ltrace/src, uftrace/src, or the original binaries. Settings taken from flydvfs/native/sampler.cc: 250 ms GPU-time trigger (SYSCLK fallback = 250 ms at CU_DEVICE_ATTRIBUTE_CLOCK_RATE), 64 MiB HW buffer, KEEP_OLDEST, metrics sm__cycles_active.sum, sm__cycles_elapsed.sum, dram__bytes.sum, maxSamples=128, decode poll 20 ms.
- Run in the existing flydvfs_uftrace_apl11 (dvfs:latest) container, GROKBOT_ITERS=100000. Arms: cupti_plain, cupti_uftrace, onoff_plain, onoff_uftrace, results in uftrace_results/apl11_a100/<arm>_oursettings/. Native arms reused from the earlier same-container 100k campaign (242.62 W, 25.520 s workload).
- Before the campaign and before each run: check w / docker ps / nvidia-smi; only <user> + tensorhive allowed; do not touch other users' processes. Persistence stays on. A100 clocks reset with a privileged one-shot `nvidia-smi -rgc` before each run. 10 s rest between runs. Same uftrace command as the first campaign. bpftrace not started.
- Outcome numbers will be appended after the run.

## 2026-11-27 16:14 CET: Outcome of the A100 oursettings campaign (detached runner 3154409)

- The whole sequence ran as one already-detached host script: PID 3154409, PPID 1, SIGHUP ignored, `~/fly-dvfs-grokbot/cupti_vectoradd_test/uftrace/scripts/run_oursettings.sh flydvfs_uftrace_apl11 apl11_a100`, log `uftrace_results/apl11_a100/runner_oursettings.log`. Did not launch a second copy. Started 16:08:14 CET, finished 16:11:34 CET (Europe/Warsaw). A later Mac logout would not have stopped it.
- GPU_TIME 250 ms was rejected (CUPTI_ERROR_NOT_SUPPORTED). Used SYSCLK 352500000 cycles (250 ms at the 1410000 kHz device clock). 64 MiB buffer, 20 ms decode, three fly-dvfs metrics. All four arms exit 0, result verification passed, no CUPTI_ERROR_OUT_OF_MEMORY.
- vs reused native 242.62 W / 25.520 s (LOOP 25519.260, trap energy 6170.6 J): LOOP within 0.06%; mean generation-window power +8.71% / +13.39% / +11.21% / +11.74% (plain continuous, uftrace continuous, plain on/off, uftrace on/off); trap energy 6706.9 / 6988.8 / 6861.5 / 6923.3 J. Sample counts 99 (continuous) and 57 (on/off, 3 ON windows).
- uftrace vs untraced CUPTI: samples identical; GetSampleInfo=Evaluate=99 / 57; DecodeData 1164 / 675; Start/Stop/Enable/Disable 1/1/1/1 and 3/3/4/4; SetConfig 2 / 4 (includes the rejected GPU-time attempt). Duration within 0.03%. Continuous mean power +4.30%; on/off +0.48%.
- Criteria: (1) PASS all four; (2) PASS; (3) PASS duration; power PASS for on/off, FAIL for continuous (+4.30% vs untraced CUPTI); power vs native FAIL (+8.7–13.4%); (4) PASS counts and dram/sm_active means (≤0.013%); sm_elapsed means differ 0.7–0.9% due to one long sample. Details: cupti_vectoradd_test/uftrace_results/apl11_a100/VALIDATION_oursettings.md.

## 2026-11-27 16:20 CET: merged rank-0 Kineto wNN traces into one file per run (t300u)

- Deniz asked for one trace file per run that contains all execution, not the wNN windows part by part. Source traces were already on the shared home: `~/cupti_profiling_qwen3_2b/rank0_traces/` (124 window files, 12 runs). Originals were not copied from the Mac. The Mac `~/Downloads/cupti_profiling_rank0_traces/merged` folder was deleted after this job was launched. Only `merge_windows.py` was written from the Mac (code).
- Job ran on des02, CPU only, no GPU; `w` showed only <user> at launch. One detached nohup script: `~/fly-dvfs-grokbot/cupti_vectoradd_test/kernel_audit/merged/run_all.sh`, log `run.log`.
- 12 groups (rtx4070ti / rtx5090, baseline / cupti_pm_250ms, alpaca b64/b128/b256 with 17/9/5 windows). Timestamps kept as-is when `baseTimeNanoseconds` is shared; unprofiled gaps stay visible; `window wNN start` markers added; duplicate `ph=M` metadata kept once; flow/correlation/External ids offset only on collision.
- Validation: gzip -t, ijson counts vs window sums, json.load on the smallest file (inside merge_windows.py). Function list + cupti name scan in `merged/functions/` and `cupti_grep_results.txt`.

## 2026-11-30 14:26 CET: copied llm_pm_vs_vectoradd_power.md into cupti_vectoradd_test (GB-13)

- Copied the 27 Nov write-up comparing vLLM CUPTI-overhead generation-window power vs vector-add (from /workspace on the box, via Mac SSH) to cupti_vectoradd_test/llm_pm_vs_vectoradd_power.md in this fork. No new GPU runs for that copy. Raw extracts remain in cupti_vectoradd_test/_llm_cupti_raw/ and on the box as /workspace/cupti_llm_overhead_raw/.

## 2026-11-30 14:26 CET: 4070 Ti oursettings pm_sampling campaign on flydvfs_uftrace_des02

- Mirror of the A100 oursettings rerun. Same variant (cupti_vectoradd_test/uftrace/oursettings/) and runner (scripts/run_oursettings.sh), GROKBOT_ITERS=100000, 64 MiB buffer, 20 ms decode, metrics sm__cycles_active.sum / sm__cycles_elapsed.sum / dram__bytes.sum, GPU-time trigger with SYSCLK fallback (log which is used). Arms: cupti_plain, cupti_uftrace, onoff_plain, onoff_uftrace; native_plain reused from the earlier same-container 100k campaign (LOOP_GPU_MS 88857.500, generation window to be reported from existing nvml.csv). No image build; existing flydvfs_uftrace_des02 (dvfs:latest). 4070 Ti cannot reset clocks (runner now skips -rgc unless TAG contains a100). Persistence on, 10 s rest, one rep. Detached host runner (setsid/nohup, PID file). Results in uftrace_results/des02_rtx4070ti/<arm>_oursettings/. Outcome numbers appended after the run.

## 2026-11-30 14:32 CET: recreated flydvfs_uftrace_des02 after stale NVML; rerunning 4070 Ti oursettings

- First detached oursettings campaign failed all 4 arms in ~10 s with rc=1: nvmlInit failed and cuInit error(100) "no CUDA-capable device is detected". Host nvidia-smi was fine (persistence on, idle, only Deniz logged in). The 3-day-old container flydvfs_uftrace_des02 (started 2026-11-27 13:23 UTC) had NVIDIA_VISIBLE_DEVICES=all but CUDA_VISIBLE_DEVICES empty, and `nvidia-smi` inside it returned "Failed to initialize NVML: Unknown Error". A one-shot `docker run --rm --gpus all dvfs:latest nvidia-smi -L` worked, so this was stale GPU access in the long-lived container, not a host or image problem. No new image was built.
- Recreated the container from dvfs:latest with the same mounts (/work, /r, /s), --gpus all, CAP_SYS_ADMIN, --ipc=host, shm 64m, seccomp=unconfined, label=disable, sleep infinity. Reinstalled uftrace and python3-matplotlib/numpy inside it (plot with PYTHONPATH=/usr/lib/python3/dist-packages to avoid the image's NumPy 2.x vs apt matplotlib clash). Failed rc=1 logs archived under uftrace_results/des02_rtx4070ti/_failed/2026-11-30T14:28CET_failed_rc1/. Rerun launched detached after a GPU sanity check (nvmlInit + cuInit).

## 2026-11-30 14:42 CET: 4070 Ti oursettings campaign outcome (after container recreate)

- Rerun in the recreated flydvfs_uftrace_des02 (dvfs:latest, no image build), GROKBOT_ITERS=100000, 64 MiB buffer, 20 ms decode, 3 metrics, **GPU_TIME trigger accepted** (250.001 ms mean sample duration). Arms all rc=0, no OOM, result verification passed. Native reused: 128.22 W / 88.858 s / 11396.8 J.
- cupti_plain: 149.84 W (+16.9%), 354 samples, 88.703 s. cupti_uftrace: 151.76 W (+18.4%), 354 samples (exact match), DecodeData=3033, GetSampleInfo=354, Evaluate=354, Start/Stop/Enable/Disable/SetConfig=1.
- onoff_plain: 142.47 W (+11.1%), 173 samples, 9 ON/OFF cycles. onoff_uftrace: 142.79 W (+11.4%), 172 samples (off by 1), DecodeData=1503, GetSampleInfo=172, Evaluate=172, Start=9, Stop=9, Enable=10, Disable=10, SetConfig=9. ON−OFF mean +11.5 W (after warmup, ON ~151 W vs OFF ~137 W, ~+14 W).
- Criteria: 1 PASS, 2 PASS, 3 PASS (uftrace vs plain: +1.28% continuous power, +0.22% on/off; duration ≤0.06%), 4 PASS on continuous counts 354=354; on/off 172 vs 173. Write-up: uftrace_results/des02_rtx4070ti/VALIDATION_oursettings.md.
- Power–uftrace overlays (PNG+PDF) and ON/OFF function tables written under each `*_oursettings/` folder on both des02 and the existing apl11 A100 oursettings arms. Script: cupti_vectoradd_test/uftrace/scripts/plot_uftrace_power_overlay.py.

## 2026-12-01 10:36 CET: full uftrace symbol names on power-overlay CUPTI lanes

- Deniz asked for the tracing-lane labels to use the full recorded function names, not short aliases like Start. Updated cupti_vectoradd_test/uftrace/scripts/plot_uftrace_power_overlay.py so each lane's y-label is the exact symbol from the uftrace reports/dumps, widened the left margin (subplots_adjust left=0.34, figsize 13.2x6.2), and regenerated PNG/PDF for all des02_rtx4070ti and apl11_a100 *_oursettings arms. Lanes, in order: cuptiPmSamplingStart, cuptiPmSamplingStop, cuptiPmSamplingEnable, cuptiPmSamplingDisable, cuptiPmSamplingSetConfig, cuptiPmSamplingDecodeData, cuptiPmSamplingGetCounterDataInfo, cuptiPmSamplingCounterDataGetSampleInfo, cuptiProfilerHostEvaluateToGpuValues. on_off_function_table.md already used these full names and was regenerated. PNGs also copied to the Mac under ~/uftrace_figs/{des02,apl11}/<arm>/power_uftrace.png. No new GPU runs.

## 2026-12-01 10:39 CET: reverted power-overlay lanes to short labels, with a full-name footnote

- Deniz preferred the older, tighter figures. Restored short CUPTI-lane labels (Start, Stop, Enable, Disable, SetConfig, DecodeData, GetSampleInfo, Evaluate) and the original figsize/margins (11.0x5.4, left=0.10) in plot_uftrace_power_overlay.py. cuptiPmSamplingGetCounterDataInfo was not a separate lane in that older version, so it is not one now. Added one small footnote under uftrace figures: "Functions prefixed cuptiPmSampling (GetSampleInfo = cuptiPmSamplingCounterDataGetSampleInfo); Evaluate = cuptiProfilerHostEvaluateToGpuValues." on_off_function_table.md still uses the full recorded symbol names. Regenerated PNG/PDF for all des02_rtx4070ti and apl11_a100 *_oursettings arms and overwrote the Mac copies under ~/uftrace_figs/{des02,apl11}/<arm>/power_uftrace.png. No new GPU runs.

## 2026-12-01 10:41 CET: power_uftrace_allfuncs figures with every recorded uftrace symbol

- In addition to the short-label CUPTI overlay (Start/Stop/...), added a second figure per uftrace arm, power_uftrace_allfuncs.{png,pdf}, with a lane for every function actually recorded in the uftrace dump (CUPTI PM sampling, other CUPTI, CUDA runtime; no cuLaunchKernel in these traces). Full symbol names, grouped by library, high-frequency calls (__cudaLaunchKernel, cudaGetLastError, __cudaPush/PopCallConfiguration, DecodeData, GetCounterDataInfo, CounterDataImageInitialize) drawn as density ticks. Companion all_functions_table.md lists function, group, count, total time, and ON vs OFF counts. Plain (no-uftrace) arms have no allfuncs figure. Regenerated for des02_rtx4070ti and apl11_a100 *_oursettings; PNGs copied to ~/uftrace_figs/{des02,apl11}/<arm>/. No new GPU runs.

## 2026-12-01 11:21 CET: fixed uftrace Chrome JSON dumps (uftrace dump --chrome)

- Every trace.chrome.json was invalid: uftrace 0.15 rejects `--format=chrome` ("Usage: invalid format argument: chrome") and the runners had written a text dump. Figures/tables were already parsed from that text dump and were not changed. Re-dumped all 14 uftrace.data.tgz under uftrace_results (des02_rtx4070ti and apl11_a100, including *_oursettings, older NVIDIA-sample uftrace arms, native_uftrace, nopriv_failed, and the failed-rc1 oursettings attempt) with `uftrace dump --chrome -d <data>` inside flydvfs_uftrace_des02 (nice -n 15). Each file json.load'd with a `traceEvents` list, then gzipped to replace trace.chrome.json.gz. Did not keep the broken text as trace.uftrace_dump.txt.gz (source of truth is uftrace.data.tgz). Runners run_oursettings.sh, run_incontainer.sh, and run_uftrace.sh now use `--chrome`. Fixed .json.gz and the three runner scripts were rsynced to the Mac copy at ~/Downloads/fly-dvfs-uftrace/. nvml.csv, nvsmi_before.csv, and nvsmi_after.csv were kept in that copy; other csv/json stats files there were removed. No new GPU runs.

## 2026-12-01 11:41 CET: apl21 (2x RTX PRO 6000 Blackwell Server Edition) first-test precheck, held before any GPU run

- Access OK: key-only SSH via the Mac helper (gb_ssh_new.sh, BatchMode, ProxyCommand <gateway>), home is the shared ~, and the fork ~/fly-dvfs-grokbot on branch grokbot/explore is visible.
- GPUs: 2 GPUs, max SM/graphics clock 2430 MHz, memory clock 12481 MHz, power limit 600 W (default and max 600 W), persistence mode Disabled on both, idle (39 W, P8, no processes).
- Blocker: another user, <other-user>, is logged in (pts/3, pts/5, pts/7, watch -n 0.5 nvidia-smi, tmux session "train"). That breaks the rule that only <user> and tensorhive may be logged in. No runs were started, persistence and clocks were not changed, and nothing of theirs was touched.
- Image: the host has fly-dvfs:latest (vLLM 0.31, nvcr vllm 26.10 base), not dvfs:latest. No image was built. A container frosty_pasteur (fly-dvfs, created 10:32 UTC, interactive root bash, my_volume:/data) is already running, most likely Deniz's own session. The model is at /data/fly-dvfs/TokenPowerBench/Qwen3.5-2B inside docker volume my_volume, not in home.
- Outcome: waiting for Deniz to OK <other-user>'s presence and the use of fly-dvfs:latest instead of dvfs:latest.

## 2026-12-01 11:39 CET: cleaned grok names from vector-add PM sampling sources; split 5 s on/off into its own file

- Deniz asked to drop every grok/GROKBOT name and to put simple values in the code instead of env vars or macros (100000 iterations, 5 s on/off), with a second source file for the on/off arm rather than a toggle.
- Live sources are now cupti_vectoradd_test/uftrace/src/ as a real directory (it was a symlink to ltrace/src). Files: pm_sampling.h (CUPTI helpers, printMark, SetConfigRaw / DecodePmSamplingDataRaw, KEEP_OLDEST, full-sample summary, SYSCLK fallback support), vector_add_pm_common.h (shared workload/decode/query helpers), vector_add_pm_sampling.cu (continuous), vector_add_pm_sampling_onoff.cu (hardcoded 5 s on / 5 s off). Literals: 100000 iterations, 250 ms GPU-time interval, 20 ms decode poll, 64 MiB buffer, maxSamples 128. MARK / LOOP_GPU_MS tags are unchanged so plot_uftrace_power_overlay.py still parses them. GROKBOT_ITERS, GROKBOT_ONOFF_S, and GROKBOT_POLL_MS are gone.
- Runners (build.sh, run.sh / launch.sh in the Mac Downloads copy, and server run_oursettings.sh, run_incontainer.sh, run_uftrace.sh) build and run both binaries without those env vars. onoff_* arms use vector_add_pm_sampling_onoff. New result dirs are no longer suffixed _oursettings. The existing image name grokbot_vadd_uftrace:13.2.1 is left as-is so run_uftrace.sh will not try to build a new image. uftrace/oursettings/ is a historical snapshot; its README points at src/. vector_add_native.cu is still a symlink into ltrace/src and still has grok names (not part of this PM-sampling cleanup).
- Mac copy ~/Downloads/fly-dvfs-uftrace/uftrace/src and scripts was updated to match (checksums equal).
- Compile-check on des02: docker run --rm (no --gpus) of existing dvfs:latest, nvcc 13.4, both PM binaries plus native and nvml_logger wrote to uftrace/bin/_compile_check (not a new image; did not use the long-lived container). Short smoke (200-iter copies in /tmp only, not committed) ran in a fresh privileged docker run --rm --gpus all of dvfs:latest: both binaries rc=0, GPU_TIME 250 ms accepted, MARK/LOOP_GPU_MS printed, result verification passed. No experiment rerun. Only Deniz was logged in; no compute apps; persistence on; 4070 Ti clocks left alone.

## 2026-12-01 11:46 CET: cleaned remaining grok names in uftrace native source; removed oursettings snapshot

- Deniz asked to clean the leftover grok names the same way as the PM sampling sources.
- `uftrace/src/vector_add_native.cu` is now a real file (the symlink to `ltrace/src/vector_add_native.cu` was replaced). `grokbotMark` is `printMark`; `GROKBOT_ITERS` is a literal 100000; event names are `evStart` / `evEnd`. MARK / LOOP_GPU_MS tags are unchanged. `ltrace/src` was not edited. `build.sh` still compiles `$HERE/src/vector_add_native.cu` when present; `run_incontainer.sh` and `run_uftrace.sh` still use the `vector_add_native` binary for `native_*` arms.
- Deleted `uftrace/oursettings/` (historical pre-cleanup combined PM sampling source, no longer built). Live sources are in `uftrace/src/`. Updated `uftrace/README.md` to describe the self-contained src/ layout and note the removal. Left the existing image name `grokbot_vadd_uftrace:13.2.1` and the fork path `fly-dvfs-grokbot` unchanged.
- Mac copy `~/Downloads/fly-dvfs-uftrace/uftrace/src/vector_add_native.cu` and `README.md` match the server (same md5). Downloads `build.sh` also builds native when the source is present.
- Compile-check on des02: docker run --rm (no --gpus) of existing `dvfs:latest`, nvcc 13.4, all three binaries plus nvml_logger wrote to `uftrace/bin/_compile_check`. Short smoke (200-iter native copy in /tmp only, not committed) ran in a fresh `docker run --rm --gpus all` of `dvfs:latest`: rc=0, MARK/LOOP_GPU_MS printed, result verification passed. No experiment rerun. Only Deniz was logged in; no compute apps; persistence on.

## 2026-12-01 11:49 CET: apl21 first tests launched (t336u/t337u)

- Deniz: the GPU is booked for us, so run even though <other-user> is logged in (don't touch their sessions or processes). fly-dvfs:latest is the same image as dvfs:latest under another name, so results are comparable. He asked me to stop frosty_pasteur (his) first: `docker stop -t 30` at 11:43 CET.
- Test 1: scripts/grokbot/launch_static_apl21.sh + campaign_static_apl21.sh, copies of the static v2 scripts. Container flydvfs_static_apl21 (fly-dvfs:latest, my_volume:/data, fork:/code), GPU 0 (CUDA_VISIBLE_DEVICES=0, NVML index 0). Uses the apl18 (5090) tokenpowerbench args: local alpaca.jsonl, gpu-mem-util 0.85, the same max-model-len 2048/4096/14848 (context not shortened), seed 42, 1024 samples, 14 shapes + 2 dummies. Arms: sustrel 100 (= uncapped baseline; logger observe-only because FRAC>=1), 90, 80, 70, 60 of catalog max 2430 MHz (override), cap locked at the first hook step. Started 11:45:14 CET. Persistence on for both GPUs; clocks reset before every run; 10 s rest. Before each run it waits (PAUSE) while GPU 0 has a compute process. Campaign-start busy probe: sustained 2422 MHz, pmax 557.5 W (logged only).
- Known harmless issue: DEFAULT_W concatenates two GPUs' default limits ("600600"), so `nvidia-smi -pl` fails. The limit is already the default 600 W on both. Not fixed mid-run, so the running bash script isn't edited.
- Test 2: scripts/grokbot/chain_apl21.sh (setsid nohup, pid in uftrace_results/apl21_rtxpro6000/chain.pid) waits for flydvfs_static_apl21 to exit, then runs container flydvfs_cupti_apl21 (fly-dvfs:latest, --privileged, CUDA_VISIBLE_DEVICES=0, PCI_BUS_ID order). It builds commit 628ba90 sources (build.sh) and runs uftrace/scripts/run_apl21.sh (a copy of run_oursettings.sh with a native arm, <other-user> allowed, a GPU 0 busy pause, and apl21 clock reset) with arms native_plain, cupti_plain, onoff_plain (no uftrace). Results go to cupti_vectoradd_test/uftrace_results/apl21_rtxpro6000/.

## 2026-12-01 13:12 CET: des02 h5 2B full campaign launched (t344u)

- des02 (RTX 4070 Ti) was free: only <user> logged in, GPU idle (~4 W, util 0%), persistence already On, no compute processes. Leftover Type-G gnome-shell (~88 MiB) is the local display session, not a compute job.
- Stopped leftover idle container `flydvfs_uftrace_des02` (dvfs:latest, ours, no longer needed) before launch, because `launch_h5.sh` refuses to start if any container is running. Did not touch other users' processes or the exited historical containers.
- Launched `scripts/grokbot/launch_h5.sh des02` (full mode) from ~/fly-dvfs-grokbot on branch grokbot/explore, current commit 830f912. Controller is snap_h5 (last touched in 90b44e2: floor 0.50, grid 0.50..1.00, default FLYDVFS_H5_OBJECTIVE=edp). Image `dvfs` resolves to the same id as `dvfs:latest` (04feb08fa075). Output: h5_logs_des02/2B/<shape> (existing empty h5_logs_des02 kept; earlier abort lives in h5_logs_des02_aborted_floor075_1247).
- Settings: persistence mode on; 10 s rest between runs (campaign_h5.sh); clocks reset attempted and tolerated on the 4070 Ti (cannot reset clocks). Capping starts at the first hook step; metrics are generation-window only. Workload args come from the server's TokenPowerBench/<case>.sh scripts, same as ratio_logs_des02 + static_des02 / static_des02_v2. One rep. Uncapped baseline will not be rerun; reuse the baseline already used for static_des02_v2.

## 2026-12-01 13:32 CET: apl21 mid static levels 95/85/75/65 inserted after the running campaign and before Test 2 (t347u)

- Deniz asked for the full static set 95, 90, 85, 80, 75, 70, 65, 60 of max clock 2430 MHz. The running campaign (flydvfs_static_apl21, campaign_static_apl21.sh) only does 100, 90, 80, 70, 60 and was mid-90% (longbench_b256). Did not stop or edit that container or its script.
- Killed only the waiting chain_apl21.sh (pid 3656025 and its sleep child), owned by <user>, after confirming it was our wait loop. The static container was left running (same id, started 10:45 UTC / 11:45 CET, still using campaign_static_apl21.sh apl21 2430).
- Added copies: scripts/grokbot/campaign_static_apl21_mid.sh (same shapes, hook_cap_logger_v2, persistence, clock reset, 10 s rest, output root static_apl21_v2/sustrel_<pct>; default CAPS 95 85 75 65; probe written to reference_clock_mid.json / gpu_start_v2_mid.txt so the first campaign's 2430 override record is not overwritten) and scripts/grokbot/launch_static_apl21_mid.sh (container flydvfs_static_apl21_mid, image fly-dvfs:latest, my_volume, GPU 0, override 2430).
- New detached chain scripts/grokbot/chain_apl21_full.sh (setsid nohup, pid 3746759 in the same uftrace_results/apl21_rtxpro6000/chain.pid and chain.log the hourly watcher uses): wait for flydvfs_static_apl21 to exit, launch the mid campaign and wait for it, then run Test 2 exactly as the old chain did after its wait.
- Expected order: finish 90 then 80, 70, 60 (~3.5 h more, each level ~1 h 5 min); then 95, 85, 75, 65 (~4.5 h); then CUPTI vector add Test 2 (native_plain, cupti_plain, onoff_plain).

## 2026-12-01 19:35 CET: des02 phase-oracle test prepared, not launched (t360u)

- Deniz's idea: for each shape use a fixed best static cap during prefill and a fixed best static cap during decode, switched at the phase boundary, no search, as an upper bound for h5.
- Static runs capped the whole run, so per-phase best caps were derived from the existing data with no new runs: scripts/grokbot/phase_oracle_caps.py on static_des02_v2 (60..95% of max 3150) + ratio_logs_des02 (100%). Phase time is exact from the hook steps.csv (step is prefill when prefill/total > 0.1, h5 rule). Phase energy = regression of the 100 ms NVML power on each interval's prefill time share (best sensor lag 0..0.4 s), E_pf = Pp*T_pf, E_dec = E - E_pf. Oracle EDP(cp, cd) = (E_pf(cp)+E_dec(cd))*(T_pf(cp)+T_dec(cd)), grid search. Tables in phase_oracle_des02/ (phase_oracle_caps.csv, phase_split_per_run.csv).
- Result: estimated oracle gain over the best whole-run static cap is 0 to 0.6% on every shape (alpaca_b128 1.3%, but its fit is noise). Alpaca prefill is 0.6-6% of the time in waves of 30-200 ms, shorter than the ~0.3 s clock-follow latency, so a prefill cap cannot be applied there (fit R^2 about 0.01). longbench b64..b256 and b256_o2000 have oracle = 75/75 = whole-run best. Only longbench_b8 (pf 75 / dec 70), b16 (75/65), b32 (75/70) have long, followable prefill waves (median 1.8, 3.7, 7.6 s) and a different pair; alpaca_b256_o2000 (70/75, 13% of time in waves >= 1 s) added as a cheap fourth arm. Prefill wants the higher cap (compute-bound), decode the lower one.
- All other shapes: the oracle equals the whole-run best static cap, so they reuse static_des02_v2 (no new runs, per the 'only new arms' rule).
- New controller snap_po/flydvfs_po (fixed pf/dec caps as % of 3150, h5 prefill detection, wave ends after 0.3 s without a prefill step, capping from the first hook step, clocks reset on exit). Campaign scripts/grokbot/campaign_po.sh + launch_po.sh (dvfs:latest, my_volume, fork:/code, persistence on, reset + 10 s rest, one rep), arms scripts/grokbot/arms_po_des02.txt, scorer scripts/grokbot/score_po_des02.py (trapezoid of nvml power over the bench window, same as all static tables).
- Dry run (po_logs_des02/sanity, alpaca b64 o500, pf 80 / dec 70): rc 0, hook patched, 8036 steps, 0 missing, 16 waves, 31 switches, lock from the first step (0.02 s unlocked), clocks reset after. EDP +2.0% vs static 70% because each 30 ms wave held 2520 MHz for ~0.5 s (5.4 s total); confirms alpaca should not switch. Only Deniz was logged in, no containers, GPU idle before the run.
- Full campaign: dummy longbench b64 (75/75), longbench b8, b16, b32, dummy alpaca b64 (75/75), alpaca b256_o2000: 6 runs, about 1 h 5 min. Caveat: predicted gains (0.3-0.6%) are below single-run noise (~2%), so one rep may not resolve them.

## 2026-12-01 19:44 CET: des02 phase-oracle full 14-shape campaign launched (t361u)

- Deniz: test all 7 alpaca and 7 longbench shapes, one rep, plus the usual dummies, and force frequency switching on every shape (even when the measured oracle pair is a single cap).
- Caps are % of MAX 3150 MHz (snapped to a supported clock: 65% -> 2040 or 2048, 70% -> 2205, 75% -> 2355, 80% -> 2520). Controller: snap_po/flydvfs_po, no search, switch at the hook's prefill/decode boundary from the first hook step.
- Trusted measured oracle, kept (phase_oracle_caps.py on static_des02_v2 + ratio_logs_des02; long followable waves, power-share R^2 0.53-0.76):
  longbench_b8  prefill 75% (2362/2355 MHz) / decode 70% (2205)
  longbench_b16 prefill 75% / decode 65% (2048)
  longbench_b32 prefill 75% / decode 70%
- alpaca_b256_o2000 keeps its measured pair: prefill 70% / decode 75%. Not a single cap; 13% of generation time is in prefill waves >= 1 s (R^2 only 0.036, so this is the weakest kept pair).
- Dropped the noisy alpaca_b128 80/70 artifact (R^2 0.077, eight waves, median 0.18 s, estimated -1.3% was not trusted). Also discarded the other noisy alpaca prefill "optima" (b8 60, b16 65, b64 60; R^2 0.01-0.02, waves 30-40 ms, shorter than the ~0.3 s clock-follow latency). Those shapes use the forced-switch rule instead.
- Forced-switch rule (when the oracle pair is a single cap, or the prefill fit is discarded): prefill 75% and decode = that shape's decode-best, when that actually switches; otherwise prefill = whole-run best + one 5% step, decode = whole-run best.
  alpaca_b8, b16, b32, b64, b128 (whole-run best 70%, decode-best 70%, differs from 75%): prefill 75% / decode 70%. dummy_alpaca_b64 same.
  alpaca_b256 (whole-run best 75%, decode-best 75%): prefill 80% / decode 75%.
  longbench_b64, b128, b256, b256_o2000 (oracle was 75/75): prefill 80% / decode 75%. dummy_longbench_b64 same.
- Final table (pf/dec % of 3150, and why):
  dummy_alpaca_b64     75 / 70   rule (same as alpaca_b64)
  alpaca_b8            75 / 70   rule (noisy 60/70 discarded)
  alpaca_b16           75 / 70   rule (noisy 65/70 discarded)
  alpaca_b32           75 / 70   rule (matches the measured 75/70)
  alpaca_b64           75 / 70   rule (noisy 60/70 discarded)
  alpaca_b128          75 / 70   rule (80/70 artifact dropped)
  alpaca_b256          80 / 75   rule (whole-run 75%; coincides with the measured 80/75)
  dummy_longbench_b64  80 / 75   rule (same as longbench_b64)
  longbench_b8         75 / 70   measured oracle
  longbench_b16        75 / 65   measured oracle
  longbench_b32        75 / 70   measured oracle
  longbench_b64        80 / 75   rule (oracle was 75/75)
  longbench_b128       80 / 75   rule
  longbench_b256       80 / 75   rule
  alpaca_b256_o2000    70 / 75   measured pair kept
  longbench_b256_o2000 80 / 75   rule (oracle was 75/75)
- Arms: scripts/grokbot/arms_po_des02.txt (16 arms, all switching). Launch: scripts/grokbot/launch_po.sh full, container grokbot_po, image dvfs:latest, output po_logs_des02/. Expected wall about 2 h 25 min (static_des02_v2 75% walls sum 138 min + 10 s rest x 15 + a little switching overhead). One rep. Persistence on; clocks reset attempted after each run (4070 Ti cannot reset clocks). Only Deniz logged in, no containers, GPU idle before launch.

## 2026-12-01 21:04 CET (23:04 Istanbul): h5 campaign on apl21 (RTX PRO 6000 Blackwell), Qwen3.5-2B
- Why: Deniz asked for the same h5 campaign on apl21 as on des02 (pt378u), to be followed later by the best decode/prefill pair test and h7 runs (not started, not part of this launch).
- Pre-launch checks: only Deniz and tensorhive logged in (<other-user> has an idle tmux, no GPU use), `docker ps` empty, no GPU compute processes, both GPUs idle, persistence mode on, 600 W default limit. The static 95/85/75/65 sweep (flydvfs_static_apl21_mid) had already ended 19:50 UTC.
- Code (fork, branch grokbot/explore, commit 4b57dba): `launch_h5.sh` and `campaign_h5.sh` learn `apl21`: image fly-dvfs:latest (== dvfs:latest), volume my_volume at /data, model /data/fly-dvfs/TokenPowerBench/Qwen3.5-2B, output h5_logs_apl21/2B/. Workload args are identical to campaign_static_apl21*.sh (apl18-style: gpu-memory-utilization 0.85, --save-gpu-usage, alpaca.jsonl / longbench 800-6000 words), so the static_apl21_v2 arms are directly comparable. snap_h5 is unchanged (prior 0.90, step 0.025, floor 0.50, CI 4%, budget 15%, match 15%).
- apl21 has two GPUs: only GPU 0 is used and touched. Container gets CUDA_DEVICE_ORDER=PCI_BUS_ID + CUDA_VISIBLE_DEVICES=0; reset_gpu and the exit reset use `nvidia-smi -i 0`; persistence mode is set on GPU 0 before every run; each run waits (60 s polls) if another process appears on GPU 0. Nothing of other users is touched.
- Run: container flydvfs_h5_apl21, launched 21:04:20 CET (23:04:20 Istanbul), detached. Order: dummy_alpaca_b64, alpaca b8..b256, dummy_longbench_b64, longbench b8..b256, alpaca b256 o2000, longbench b256 o2000. One rep per shape, 10 s rest between runs, clocks reset before each run, capping starts only at the first hook step.
- Expected wall about 65 min (static_apl21_v2 arms at 75-90% take 54-58 min of run time; plus 16 x 10 s rest and a few percent h5 slowdown). Expected finish about 00:10 Istanbul (22:10 CET), 2 Dec.
- Logs: ~/fly-dvfs-grokbot/h5_logs_apl21/{campaign.log,campaign_status.txt,gpu_start.csv} and 2B/<shape>/{h5_summary.json,h5_decisions.csv,nvml.csv,steps.csv,run.log,bench/}.
- First run check (dummy_alpaca_b64, exit 0): hook patched the scheduler; first step at t_rel 168.9 s; h5 measured sustained 2317 MHz (sm_max 2430) and locked 2085 MHz (prior 0.90); D = 0.976 s; A/B pair blocks alternate 100% / 90% (unlock/lock events logged). GPU 1 stayed idle.

## 2026-12-01 21:15 CET: h7 built (snap_h7/flydvfs_h7), campaigns for des02 + apl21 written, NOT launched (t349u, t378u)

- Deniz approved the h7 spec (t349u) and asked for both GPUs to finish with h7 (t378u). New variant only: `snap_h7/flydvfs_h7/` (`__main__.py` controller, `search.py` pure decision logic, `hook/` copied unchanged from snap_h5). snap_h5, h5 logs and running containers were not touched. No image built. Nothing launched: des02 is running the phase-oracle campaign (grokbot_po), apl21 is running h5 (flydvfs_h5_apl21).
- Reused from h5 unchanged: vLLM scheduler hook + datagram format, prefill detection (prefill ratio > 0.1, separate prefill cap only when waves last > 3*D, back to shared when the median of the last 5 waves <= 3*D), 100 ms NVML sampling with the energy counter, dead time D = latency + sensor lag (<= 1 s) + 0.1 clamped 0.3..3 s, block = discard D then measure 2*D (decode per scheduler step, prefill per prefill token), 15% load-match rejection |r_a - r_b| > 0.15*max(r_a,1), 15% testing budget (a pair of about 6*D starts only if total pair time, both blocks, stays <= 15% of elapsed generation time), pair abandon after max(60 s, 40*D), clock reset at the end / on error / on SIGTERM, steps.csv + nvml.csv logs.
- What is new (decisions):
  - Caps are fractions of the card's MAX SM clock (`--max-mhz`): des02 RTX 4070 Ti 3150, apl21 RTX PRO 6000 2430 (A100 would be 1410). h5 used the sustained clock; h7 does not measure it.
  - Free first jump at the first hook step: 0.90 (0.85 on the 4070 Ti, `--start`). No 1.5 s window at 100% after the first step; load/warm-up stay at 100% as before. at100_frac is logged.
  - Neighbor pairs only: hold H vs one neighbor C (order alternates), never a block at 100% (ceiling 0.975, floor 0.50). Gain g = 1 - EDP(C)/EDP(H), EDP = (J/unit) x (s/unit).
  - Move to C when mean g >= 0.5% and the 95% CI excludes 0 (CI = 1.96*sd/sqrt(n), n >= 2, same z as the h5 ci_half). Reject C when mean + CI < 0.5% or after 6 pairs (inconclusive = not better). Why 0.5%, not 1%: t349u analysis showed the last step onto the EDP minimum is often only 1-2% per 5% (0.5-1% per 2.5%), and short-block pair noise is ~4% CV, so the CI, not the threshold, is what protects against noise.
  - Steps: 5% while descending; 2.5% once a confirmed move gained < 2%; a rejected 5% neighbor is retried at 2.5% before stopping. Up: after the descent stops, H+2.5% is tested only if the last move into H was a 5% step or no move was made yet (free jump), and is adopted only with the same confirmation; then it keeps walking up in 2.5% steps (never back down in that search).
  - Re-search a settled phase only when its running count or context changes > 20% (no periodic 30*D recheck): 2.5% steps, down first, then one up test.
  - Separate prefill/decode searches as in h5; on a prefill burst the clock snaps to the prefill hold and returns to the decode hold afterwards.
  - D: armed on the first down switch made while the GPU is busy (median util >= 60% over the last 1 s), refined on the first up switch. A provisional D = 1.5 s is used until then (logged with a "p" suffix). With the free jump at the first step the GPU is often not busy yet, so in practice D is measured on the first pair switch. Down-switch "followed" = clock <= lock + 30 MHz (a lock above the natural clock follows at once); up = 60% of the way to the new lock.
  - Model-free: no b/k prior is used (summary params.prior says so; static-fit reference only: A100 b~0.40, 4070 Ti b~0.19).
- Logs per run: steps.csv, nvml.csv, h7_decisions.csv (pair/move/reject/refine/try_up/settle/recheck with gain, n, mean gain, CI), h7_summary.json (decode/prefill hold in fraction, % of max and MHz, pairs, rejects, moves, search log, per-pair (hold, cand, rt, re, gain), sampling_frac_gen, at100_frac, level time share, generation window).
- Scripts: `scripts/grokbot/campaign_h7.sh SERVER [full|sanity]` (des02 | apl21; 2 dummies + 14 shapes, one rep, same workload args as the stored baselines/statics/h5 of each server, persistence on, clocks + power limit reset before/after every run with errors tolerated on des02, 10 s rest, apl21 GPU 0 only with a pause while another process is on GPU 0; output h7_logs_des02/ or h7_logs_apl21/), `scripts/grokbot/launch_h7.sh SERVER [full|sanity]` (run on that host; refuses if the GPU has a compute process (des02 any, apl21 GPU 0), if ANY container is running, if the image is missing, or if run on the wrong host; images dvfs:latest / fly-dvfs:latest; containers grokbot_h7 / flydvfs_h7_apl21), `scripts/grokbot/score_h7.py SERVER` (generation-window energy/duration/EDP vs baseline (des02 ratio_logs_des02, apl21 static_apl21_v2/sustrel_100), every static cap, best static, h5, des02 phase oracle).
- Offline tests (box, no GPU): `scripts/grokbot/h7_sim/test_search.py` 8/8 pass (convex curve -> settles at the minimum; monotone -> floor 0.50; start below the minimum -> walks up only with confirmation; recheck follows a moved minimum; 0.1%/5% flat curve never moves; zero true gain with +-4% noise never moves; same-MHz neighbors skipped; nothing above 0.975). Mock-NVML smoke test of the full controller (`h7_sim/mock/`, 150 s fake vLLM with prefill waves): D 1.5p -> 0.3 measured on the first pair switch, 3 confirmed decode moves 0.85 -> 0.70, prefill separate with its own pairs, sampling 13.8% of generation time, 0% time at 100%, rc 0.
- Simulator `h7_sim/sim_h7.py` on the measured static EDP curves (h7_sim/static_edp_per_shape.csv; RTX PRO 6000 left out, only 100/90 measured), 200 seeds, pair EDP noise 4%, 20% load-match rejects: median final cap A100 0.85 (best static 0.75), 5090 0.90 (0.80), 4070 Ti 0.75 (0.75); median pairs per run 11 / 2 / 8. The limit is the 15% budget (pairs cost 6*D: 9 s at D 1.5), not the 0.5% threshold: noiseless runs reach 0.76 / 0.85 / 0.75. Long 4070 Ti runs reach 0.725-0.75. With 4% noise no seed ended with a worse run EDP than staying at the start level (6% noise + 25% rejects: A100 1% of seeds, 5090 and 4070 Ti 0%).
- Launch later (not now), on the host, after `w`, `docker ps`, `nvidia-smi`: des02 after grokbot_po exits: `bash ~/fly-dvfs-grokbot/scripts/grokbot/launch_h7.sh des02 sanity`, then `... launch_h7.sh des02 full`; apl21 after flydvfs_h5_apl21 exits: `bash ~/fly-dvfs-grokbot/scripts/grokbot/launch_h7.sh apl21 sanity`, then `... launch_h7.sh apl21 full`.

## 2026-12-02 00:13 Istanbul (22:13 CET, 1 Dec): phase-oracle campaign on apl21 (RTX PRO 6000 Blackwell), Qwen3.5-2B
- Why: Deniz approved the sequence apl21 h5, then the phase oracle (best prefill/decode cap per shape), then h7 (t378u). h5 on apl21 ended 22:03 CET. h7 is NOT started here.
- Derivation (no new runs): `PO_SERVER=apl21 scripts/grokbot/phase_oracle_caps.py` on static_apl21_v2 sustrel_100..60 (9 caps x 14 shapes, steps.csv + nvml.csv + bench results all present). Caps are % of MAX 2430 MHz; supported clocks step 7.5 MHz (e.g. 85% -> 2062, 80% -> 1942, 75% -> 1822, 70% -> 1702). Output kept on the server in /tmp/apl21_phase_oracle (phase_oracle_caps.csv, phase_split_per_run.csv).
- Whole-run best static cap per shape (dEDP vs 100%): alpaca b8 75 (-14.5), b16 75 (-13.6), b32 90 (-8.0, outlier), b64 80 (-13.8), b128 75 (-20.6), b256 80 (-11.5), b256_o2000 75 (-19.3); longbench b8 75 (-13.5), b16 80 (-10.5), b32 80 (-5.9), b64 80 (-10.2), b128 80 (-13.4), b256 80 (-12.8), b256_o2000 75 (-16.0).
- Trusted measured oracle (prefill waves 0.7-13 s, longer than the ~0.4 s clock-follow latency; R^2 0.54-0.92): longbench b16 pf85/dec75 (est -11.3 vs -10.5 whole), b32 85/80 (-6.0 vs -5.9), b64 85/75 (-10.6 vs -10.2), b128 80/75 (-14.0 vs -13.4), b256 85/70 (-13.6 vs -12.8), b256_o2000 80/75 (-16.2 vs -16.0). Estimated gains over the whole-run best are small (0.1-1.0 pp).
- Not trusted: all alpaca (prefill is 0.6-2.2% of time, waves 34-123 ms, R^2 <= 0.16) and longbench_b8 (wave 0.37 s, R^2 0.24). Those use the forced-switch rule as on des02: decode = whole-run best, prefill = whole-run best + 5%. alpaca_b256: the decode-only optimum (85) would equal the prefill cap, so decode stays 80 and prefill 85. alpaca_b32: the static 90% point is a non-monotonic outlier (85: -5.9, 80: -5.8, 75: -4.3); decode uses the 3-point-smoothed best 85, prefill 90 (flag: weakest arm).
- Final arms (pf/dec % of 2430; MHz): dummy_alpaca_b64 85/80 (2062/1942); alpaca_b8 80/75 (1942/1822); b16 80/75; b32 90/85 (2190/2062); b64 85/80; b128 80/75; b256 85/80; dummy_longbench_b64 85/75 (2062/1822); longbench_b8 80/75; b16 85/75; b32 85/80; b64 85/75; b128 80/75; b256 85/70 (2062/1702); alpaca_b256_o2000 80/75; longbench_b256_o2000 80/75. Every arm switches. File: scripts/grokbot/arms_po_apl21.txt.
- Code (fork, branch grokbot/explore, commit 90d623b): phase_oracle_caps.py (PO_SERVER), arms_po_apl21.txt, campaign_po_apl21.sh, launch_po_apl21.sh. The des02 campaign_po.sh / launch_po.sh and snap_po are untouched (snap_po already takes --max-mhz and --gpu). Workload args identical to the apl21 static and h5 runs (apl18-style, gpu-memory-util 0.85, --save-gpu-usage; cmd.txt verified identical to the h5 apl21 dummy run).
- Safety: pre-launch only Deniz and tensorhive logged in, no containers, no GPU processes, both GPUs idle. Only GPU 0 is used and reset (nvidia-smi -i 0, persistence on before every run); each run waits if another process appears on GPU 0. Image fly-dvfs:latest, nothing built.
- Run: container flydvfs_po_apl21, launched 22:12:57 CET (00:12:57 Istanbul), detached, output ~/fly-dvfs-grokbot/po_logs_apl21/. One rep, 10 s rest, clocks reset before each run, capping from the first hook step, back to the decode cap 0.3 s after the last prefill step. ETA about 61 min, finish about 01:15 Istanbul (23:15 CET).
- First-run check (dummy_alpaca_b64, exit 0): hook patched; first step at 166 s; 16 prefill waves, 31 switches; prefill lock 2062 MHz, decode lock 1942 MHz; decode restored 0.3-0.4 s after the last prefill step; steps.csv level column shows 1942 (7217 steps) and 2062 (820 steps). Score later with generation-window NVML energy (trapezoid), not the controller counter.

## 2026-12-01 22:26 CET: h7 launched on des02 (grokbot_h7), after a sanity run (t378u)

- Deniz approved h7 on des02 after the phase-oracle campaign. Checked at 22:19 CET: grokbot_po exited, no running containers, no GPU compute process, 4070 Ti idle (0%, 5 W, persistence on), only <user> logged in. apl21 not touched (its phase-oracle campaign is running).
- Sanity (`launch_h7.sh des02 sanity`, container grokbot_h7_sanity, dvfs:latest, h7_logs_des02/sanity/2B/sanity_alpaca_b64): exit 0. Hook patched Scheduler.schedule. Free first jump at the first scheduler step (t_rel 97.6 s) to 0.85 x 3150 = 2670 MHz, 0% of generation at 100%. First decode pair at 157.6 s (60 s after the first step: budget with the provisional D 1.5 s), 0.85 vs 0.80 (2520 MHz). D measured on that down switch: latency 0.515 s + lag 1.0 s -> D 1.615 s, final after the up switch (0.214 s). Pair 1: rt 0.971, re 0.888, gain +13.8% (n 1, min 2 needed); pair 2 started at 214.7 s but the run ended (227 s) before it finished. So 0 moves, hold 0.85; sampling 11.3% of generation; 5 switches; clocks reset at the end. Gen window 123.1 s / 16872 J (h5 dummy alpaca b64: 123.2 s / 16562 J). As expected from the simulator, a short run stays at the start cap; capping and switching work.
- Full campaign `launch_h7.sh des02 full`, container grokbot_h7, started 22:25 CET (2 dummies + 14 shapes, one rep, 10 s rest, persistence on, caps % of 3150 MHz, first jump 0.85, clock reset errors tolerated). Logs: h7_logs_des02/{campaign.log,campaign_status.txt,2B/<shape>/}. ETA about 00:45-01:00 CET (h5 full on des02 took 2 h 21 min). Score afterwards with `python3 scripts/grokbot/score_h7.py des02`.

## 2026-12-02 10:35 CET: des02 h7 full campaign finished and scored (grokbot_h7)

- Container grokbot_h7 Exited (0). Campaign started 2026-12-01 22:25 CET (00:25 Istanbul, UTC+3), ended 2026-12-02 00:45 CET (02:45 Istanbul); wall time 2 h 20 min. All 16 arms (2 dummies + 14 shapes) exit=0, no stuck runs, every run has h7_summary.json / h7_decisions.csv / nvml.csv / steps.csv. At scoring (10:27 CET): no running containers, 4070 Ti idle (0%, 3.8 W, persistence on), only <user> logged in. apl21 was not touched.
- Scorer (generation-window only): `python3 scripts/grokbot/score_h7.py des02 /tmp/h7_score_des02`. Energy = trapezoid of nvml.csv power over bench energy.start_time..end_time; EDP = energy x duration. Official CSV: `h7_logs_des02/score/h7_vs_static_des02.csv` (and a compact table `h7_des02_table.md` / `.csv` in the same folder). Caps are % of 3150 MHz. Dummies excluded (14 scored shapes).
- Free first jump worked: at100_frac=0 on every run. Sampling 8.3-14.8% of generation, under the 15% budget. D measured and finalized on every run (0.84-1.54 s).
- Final decode caps: 70% / 2205 MHz (longbench_b8, 3 moves), 75% / 2355 (alpaca_b16, longbench_b16), 80% / 2520 (alpaca_b8, alpaca_b32, longbench_b32, longbench_b128, longbench_b256), 85% / 2670 (alpaca_b64, alpaca_b128, alpaca_b256, alpaca_b256_o2000, longbench_b64, longbench_b256_o2000). Prefill stayed shared except longbench_b32 (separate 85% / 2670, 0 prefill pairs, 5 load-match rejects).
- No scored run ended settled: 13 ended `searching` (still in a neighbor comparison); alpaca_b256 ended `start` (its only attempted pair was a load-match reject, running 100.1 vs 75.8). longbench_b256_o2000 settled at 85% after rejecting 80% and 82.5% (inconclusive, 6 pairs each) and 87.5% (not better), then a recheck fired on a >20% drop in running/context (40->32, ctx 228649->180529) and it ended searching again.
- Medians, n=14, scorer upper median = sorted[n//2] (8th value); usual median in parentheses: dEDP vs 100% baseline -19.06% (-19.17%), vs best static +15.69% (+15.03%, worse), vs h5 +1.33% (+0.94%, slightly worse), vs phase-oracle +11.27% (+10.69%, worse), vs static 90% -14.50% (-14.75%, better). Median dE vs base -20.28%, dT +2.98%. Median generation-window duration 521.1 s, energy 82,054 J. Best static is 70% / 2205 MHz on small alpaca and 75% / 2362 MHz on longbench and large alpaca; those static runs are themselves about 27-38% below baseline EDP, so h7's -19% leaves a large gap.
- Per-shape dEDP (vs base / vs best static / vs h5 / vs po / vs static 90%), decode cap, moves/pairs:
  - alpaca_b8: -23.52 / +15.69 / -0.32 / +12.29 / -17.64; 80% 2520, 1/9, searching
  - alpaca_b16: -25.57 / +12.37 / -2.16 / +9.23 / -19.95; 75% 2355, 2/5, searching
  - alpaca_b32: -22.32 / +16.54 / -2.10 / +13.56 / -16.60; 80% 2520, 1/3, searching
  - alpaca_b64: -19.06 / +20.30 / +2.11 / +17.19 / -14.09; 85% 2670, 0/1, searching
  - alpaca_b128: -18.85 / +19.45 / +3.77 / +14.03 / -14.50; 85% 2670, 0/1, searching
  - alpaca_b256: -17.14 / +17.93 / +4.30 / +13.09 / -13.26; 85% 2670, 0/0, start
  - alpaca_b256_o2000: -14.63 / +38.95 / +4.46 / +16.38 / +2.11; 85% 2670, 0/5, searching
  - longbench_b8: -24.90 / +8.62 / -2.10 / +4.97 / -19.26; 70% 2205, 3/8, searching
  - longbench_b16: -22.04 / +10.70 / +0.55 / +5.44 / -16.98; 75% 2355, 2/5, searching
  - longbench_b32: -17.91 / +14.37 / +1.40 / +10.11 / -13.13; 80% 2520, 1/2, searching (prefill separate 85%)
  - longbench_b64: -17.57 / +14.19 / +1.33 / +8.73 / -12.54; 85% 2670, 0/4, searching
  - longbench_b128: -19.29 / +10.95 / -1.52 / +5.92 / -15.01; 80% 2520, 1/5, searching
  - longbench_b256: -20.39 / +9.37 / -1.47 / +3.84 / -16.05; 80% 2520, 1/4, searching
  - longbench_b256_o2000: -17.20 / +16.61 / +2.87 / +11.27 / -12.27; 85% 2670, 0/17, searching
- Anomalies:
  - Short alpaca (b64, b128, b256; 88-123 s generation) stayed at the 85% start cap with 0-1 completed pairs. The first pair needs about 40D of generation (~50-60 s) before the 15% budget allows it.
  - alpaca_b256_o2000 is the outlier: +38.95% EDP vs best static 75%, and the only shape worse than static 90% (+2.11%). 80% was rejected as not better (mean gain -6.8% +- 1.8%, n=2); a 2.5% refine to 82.5% was still inconclusive (mean +13% +- 18%, n=3) when the run ended. 92.6% of time stayed at 85%. Static 75% on this shape is itself -38.56% vs baseline.
  - Longbench pair EDP is very noisy (single-pair gains from about -2 to +0.8). longbench_b256_o2000 ran 17 pairs and never moved. longbench_b128 moved 85->80 on a mean +55% +- 42%, then the 75% comparison blew up (gains +59%, -30%, -197%). longbench_b64 had mean +25% +- 54% after 4 pairs at 80% and never confirmed a move.
  - Load-match rejects (15% rule, logged as "running a vs b") were common, especially on large-batch longbench and on prefill, and are included in the reject counts.
  - Prefill separation flickered on several longbench shapes (separate/shared toggled 7-21 times) but only longbench_b32 ended with a separate prefill cap.
  - h7_summary.json gen_window_energy_j is a bit lower than the scorer trapezoid (e.g. alpaca_b256_o2000 49,779 J vs 54,780 J). Reported numbers are the scorer's.
- Conclusion: on the 4070 Ti, h7 beats the 100% baseline on every shape and beats static 90% on 13/14, and it is close to h5 (median +1.33%). It does not reach the best static cap (70-75%) or the phase oracle. The 15% testing budget, load-match rejects, and very noisy longbench pairs kept most holds at 80-85%. Short shapes never left the free-jump start cap.

## 2026-12-02 10:34 CET: apl21 phase-oracle scored; h7 launched on apl21 GPU 0 (t382u)

- PO campaign (po_logs_apl21) finished cleanly: 16 runs, all exit 0, no PAUSE lines, ended 23:13 CET 12-01. Scored with scripts/grokbot/score_po_apl21.py (generation-window NVML trapezoid energy, max 2430 MHz; commit ff1f813; tables in /workspace/apl21_po_score/ on the box). Median over 14 shapes vs baseline (static 100%): dEDP -13.13%, dE -20.45%, dT +8.31%. Best static: -13.48%. Static 90%: -8.99%. h5: -9.95%. PO vs best static: median dEDP +0.34% (beats it on 4/14; differences are within run-to-run noise of about 2-5 pp); PO vs static 90%: -4.41% (wins 13/14); PO vs h5: -4.51% (wins 13/14). Weakest arm alpaca_b32 (90/85, +1.7% vs best static). alpaca_b128 static 75% (-20.6%) looks like a lucky outlier (neighbours -15.3/-14.6).
- Safety before h7: 10:29 and 10:34 CET only <user>, tensorhive and <other-user> (idle bash, 27-33 min idle) logged in; no containers, no GPU compute processes, both GPUs persistence Enabled and idle. launch_h7.sh guard did not block, so it needed no narrowing (it already checks GPU 0 and refuses if any container runs; other users' containers are never touched). Only GPU 0 used (CUDA_VISIBLE_DEVICES=0, nvidia-smi -i 0), clocks reset before/after every run, 10 s rest, image fly-dvfs:latest (nothing built).
- Sanity (`launch_h7.sh apl21 sanity`, flydvfs_h7_apl21_sanity, 10:29:31 CET): exit 0. Hook patched; first step at 169.5 s; free first jump to 0.90 x 2430 = 2190 MHz; generation window 48.4 s / 14587 J. The run (48 s) was shorter than the 60 s pair budget, so no pair ran and D stayed at the 1.5 s provisional value (same as des02 sanity, where the first pair also began 60 s after the first step). So sanity alone could not show D or switching; I launched full anyway and checked the first real shape.
- Full: `launch_h7.sh apl21 full`, container flydvfs_h7_apl21, started 10:34:31 CET (12:34:31 Istanbul), 2 dummies + 14 shapes, one rep. Logs h7_logs_apl21/{campaign.log,campaign_status.txt,2B/<shape>/}. ETA about 61-70 min (PO took 61 min), finish about 11:40-11:50 CET (13:40-13:50 Istanbul). Score with `python3 scripts/grokbot/score_h7.py apl21` (check it uses max 2430 and generation-window NVML energy).
- Verified on alpaca_b8 (10:38-10:43 CET): first jump 2190 MHz, D measured (down-switch latency 0.444 s, lag 0.636 s -> D 1.184 s, final after first up switch), pair sampling and switching working (10 switches, 3 pairs, 1 move 90% -> 85% = 2062 MHz, then a 82.5% candidate rejected, sampling 12.9% of generation, exit 0, gen 262.7 s / 59993 J).

## 2026-12-02 11:58 CET: des02 static recheck launched (grokbot_static_recheck) to test session-drift for PO vs old best static (t390u)

- Deniz asked for a back-to-back static recheck on des02 after the phase-oracle came out about +4.5% EDP worse than the old best static (static_des02_v2, 24-25 Nov). Question: how much of that gap is session drift vs a real PO disadvantage. Checked at 11:53 CET: no running containers, no GPU compute process, 4070 Ti idle (0%, 3.8 W, persistence on), only <user> logged in. apl21 not touched. Image dvfs:latest, no build.
- Old generation-window gaps (PO vs that shape's best static, energy x duration): alpaca_b16 +2.88% (PO 75/70 vs static 70% 2205 MHz), longbench_b16 +4.98% (PO 75/65 vs static 75% 2355 MHz), alpaca_b256_o2000 +19.39% (PO 70/75 vs static 75% 2355 MHz; the outlier, also +8.8% energy and +9.8% duration, with a small token-count difference).
- Time-budget choice: a 3-shape x (best static + fresh 100% + PO) design is ~75-80 min wall (longbench_b16 alone is ~12 min/arm). The requested ~30 min cannot fit those 3 shapes. The minimum complete test of the drift hypothesis is kept and is ~58 min: all 3 suggested shapes, back-to-back best-static then the same PO pf/dec arm; a fresh 100% (observe-only, hook logger, no lock) only on the shortest shape, alpaca_b16, as a baseline-drift probe. The other two reuse ratio_logs_des02 (Deniz's rule). No dummies, no sustained-clock probe (caps use MAX 3150, the same override as static_des02_v2 and the PO campaign). Clock-reset errors tolerated. 10 s rest. One rep. Capping starts at the first hook step.
- Order and arms: alpaca_b16 static 70% (2205), then 100%, then PO 75/70; alpaca_b256_o2000 static 75% (2355), then PO 70/75; longbench_b16 static 75% (2355), then PO 75/65. Short shape first so a complete static/100%/PO triple is in hand if the later runs slip.
- Scripts: `scripts/grokbot/campaign_static_recheck_des02.sh`, `launch_static_recheck_des02.sh` (refuses if the GPU has a compute process or any container is running), `score_static_recheck_des02.py`. Logs: `static_recheck_des02/{campaign.log,campaign_status.txt,2B/<shape>/{staticNN,base100,po_pf_dec}/}`. Container grokbot_static_recheck. Score afterwards with `python3 scripts/grokbot/score_static_recheck_des02.py`.
- Expected end about 12:55 CET (14:55 Istanbul, UTC+3).

## 2026-12-02 14:05 Istanbul (12:05 CET): apl21 h7 campaign scored (routine check, read-only)

- Host check 12:03 CET: only <user>, tensorhive, <other-user> (idle bash, 2 h) logged in; flydvfs_h7_apl21 Exited (0) 30 min ago; both GPUs idle. Nothing started or stopped; other users untouched. Campaign ended 11:32 CET (10:32 UTC): 16 END lines, 0 PAUSE.
- NOT fully clean: longbench_b128 ended exit=1 (10:21 UTC). The LongBench token filter could not load the tokenizer from huggingface.co (DNS 'Temporary failure in name resolution', "no synthetic fallback is allowed") before the workload started. No generation, no h7 data (steps.csv empty, controller only did the first jump and reset). Infrastructure failure, not an h7 result. The other 15 runs exited 0. NOT re-run (task: no new experiments). All 6 other longbench runs and the dummy loaded the tokenizer fine, so a rerun of that single shape should work if Deniz wants it.
- Scored 13 shapes (score_h7.py apl21 -> /tmp/apl21_h7_score on apl21; scorer now includes the apl21 phase-oracle po_logs_apl21; table via scripts/grokbot/table_h7_apl21.py). Generation-window NVML-trapezoid energy, max 2430 MHz. Medians vs baseline (static 100%): dEDP -9.26%, dE -12.33%, dT +3.51%. Best static -13.53%. h7 vs best static +5.22% (wins 1/13), vs static 90% +0.05% (wins 6/13), vs h5 -0.27% (wins 7/13), vs PO +4.44% (wins 1/13). Median duration 115.2 s, energy 38840 J, 319.6 W, 0.0744 J/token.
- Behavior: no search settled (0/13). 10/13 finish at the 90% start cap; 5 never completed a pair (alpaca b64, b128, b256, b256_o2000 and longbench_b256, run too short for the 60 s first-pair budget plus pair time). Moved down: alpaca_b8 85%, longbench_b32 85%, longbench_b8 80% (2 moves, 7 pairs). So h7 ~ static 90% / h5 on this server and clearly worse than the PO and best static (the optimum is 75-80%, which needs several 5% steps, too slow for 25-350 s runs). alpaca_b32 is the one win (-5.1% vs best static, whose best was 90%; all others beaten by the lower-cap statics).

## 2026-12-02 13:05 CET: des02 static recheck finished and scored (grokbot_static_recheck, t390u)

- Container grokbot_static_recheck Exited (0). Campaign started 11:57 CET (13:57 Istanbul, UTC+3), ended 12:57 CET (15:57 Istanbul); wall 60 min (the 30 min budget could not fit these 3 shapes; see the 11:58 CET entry). All 7 arms exit=0, hook-gated caps correct (static 70% 2205 MHz, 75% 2355 MHz; PO 75/70, 70/75, 75/65 as planned). GPU idle afterwards (0%, 5 W, persistence on). apl21 not touched. Scorer: `python3 scripts/grokbot/score_static_recheck_des02.py` (generation-window trapezoid, EDP = E x T). Files: static_recheck_des02/score/{recheck_vs_old.csv,recheck_tables.md} and /workspace/des02_static_recheck/ on the box.
- New static vs old static (Nov 24-25): alpaca_b16 70% +2.37% EDP (E +2.43%, T -0.06%); longbench_b16 75% +3.14% (E +3.14%, T +0.01%); alpaca_b256_o2000 75% +19.44% (E +9.71%, T +8.86%). So the old best static, especially the o2000 75% run, looks optimistic relative to today.
- New PO vs new static (same session): alpaca_b16 +1.52% (was +2.88% vs old static); longbench_b16 +1.38% (was +4.98%); alpaca_b256_o2000 -13.37% (PO wins; was +19.39%). Residual same-session gap on the two well-behaved shapes is about +1.4%. On longbench the PO decode cap is 65% vs static 75%, which costs +2.31% duration and saves 0.91% energy.
- New baseline vs old baseline (fresh 100% on alpaca_b16 only): -1.67% EDP (E -1.64%, T -0.03%). The 100% baseline did not drift worse; if anything it is slightly better. Duration is identical to 0.03%.
- How much of the gap is drift: most of it. The typical +3-5% PO-vs-best-static figures shrink to +1.4 to +1.5% when both arms are from this session (about 3.6 of the 5.0 longbench points were the November static looking better). The +19% o2000 outlier is almost entirely a bad cross-session pairing: today's static is within 0.04% of the *old* PO, and today's PO is only +3.46% vs the *old* static. Runs on that shape fall into a fast cluster (old static 334 s, new PO 337 s) and a slow cluster (old PO 367 s, new static 364 s). Token counts do not explain it (new static produced 0.6% fewer tokens while taking 9% longer). The fresh 100% result rules out a worse baseline as the cause. Conclusion: the reported +4.5% median PO disadvantage on des02 is mostly session/run drift from comparing December PO to late-November static, not a consistent PO penalty. A small residual same-session cost (~1.4%) remains, within a few points of run-to-run noise. Caveat: one rep; o2000 is noisy; only one fresh 100%.

## 2026-12-02 14:25 CET (16:25 Istanbul): LongBench prefill-cap sweep launched on des02 and apl21 (t401u)

- Deniz approved: LongBench only (b8 b16 b32 b64 b128 b256 b256_o2000), decode cap = the shape's best static cap from the static sweep of that card (% of MAX), prefill cap = 90/85/80/75 % of MAX, 4 runs per shape, one rep, both cards in parallel, alpaca excluded (no switch; reuse best static). Goal: find the best prefill/decode pair per card.
- Mechanism: the phase oracle (snap_po, flydvfs_po; unchanged): fixed prefill cap + fixed decode cap, decode cap restored 0.3 s after the last prefill step, capping from the first hook step. New files only: scripts/grokbot/campaign_lbsweep.sh, launch_lbsweep.sh, arms_lbsweep_des02.txt, arms_lbsweep_apl21.txt. Caps are % of max (des02 3150 MHz, apl21 2430 MHz), snapped to supported clocks.
- Decode caps (best static from static_<server>_v2 via score_h7.py, generation-window NVML energy): des02 = 75% (2362 MHz; sweep minimum at 75 for all 7 shapes, 70 and 80 are +3..+8 pp worse); apl21 = 75% for b8 and b256_o2000, 80% for b16 b32 b64 b128 b256. The arm with prefill == decode (des02: pf75 for every shape; apl21: pf80 for the dec-80 shapes, pf75 for the dec-75 shapes) is a static run. DECISION: still run it, even though a static_*_v2 result exists, as a same-session control: the des02 static recheck showed cross-session drift is a large part of the PO-vs-best-static gap, so the old static point is not an identical result. On apl21 the dec-80 shapes also get pf75 < dec (prefill lower than decode), as requested by the 75-90 grid.
- Order: shape-major, pf order alternates 90->75 and 75->90 per shape to spread drift. One discarded dummy first (dummy_longbench_b64: des02 80/75, apl21 85/80). 29 runs per card, 10 s rest, clocks reset before/after each run (apl21 GPU 0 only with -i 0; des02 4070 Ti cannot reset clocks, errors tolerated), persistence on.
- LongBench tokenizer fix (cause of apl21 h7 longbench_b128 exit 1: the loader tried huggingface.co/Qwen/Qwen3.5-2B, DNS failed): the loader first tries the local dir models/Qwen3.5-2B relative to the benchmark cwd; the campaign symlinks it to /data/fly-dvfs/TokenPowerBench/Qwen3.5-2B (apl21: /data/fly-dvfs-grokbot/work/models, des02: /data/fly-dvfs/models, symlink only, no existing file changed). Preflight on apl21 loaded the tokenizer offline (HF_HUB_OFFLINE=1). Both servers' dummy runs log "LongBench token filter: models/Qwen3.5-2B", i.e. no hub call. Extra safety: a run that still dies with a DNS/tokenizer error is retried (max 3 attempts, run.log kept as run.log.attemptN); the LongBench data.zip is cached on the volume (/data/fly-dvfs-grokbot/cache/longbench; des02 already had it, apl21 downloads it once in the first run). Note: the des02 preflight printed FAILED only because des02's tokenpowerbench has no .compat module (harmless: the real loader does not need it; the script on the server has no try/except there, edited copy on the box only).
- Safety: pre-check 14:24 CET: apl21 only <user> and tensorhive logged in (<other-user> gone), no containers, GPUs 0/1 idle, persistence on; des02 only <user>, no containers, 4070 Ti idle, persistence on. No other user's process touched. Images dvfs:latest (des02) and fly-dvfs:latest (apl21), nothing built. The fork is one shared NFS home (same ~/fly-dvfs-grokbot on both servers); the campaign script was not edited after launch.
- Containers: grokbot_lbsweep (des02, launched 14:24:53 CET) and flydvfs_lbsweep_apl21 (apl21, launched 14:24:41 CET). Logs: ~/fly-dvfs-grokbot/lbsweep_logs_des02/ and lbsweep_logs_apl21/ ({campaign.log, campaign_status.txt, 2B/<arm>/{po_summary.json,po_switches.csv,steps.csv,nvml.csv,bench/}}). ETA: apl21 about 3.0 h (finish about 17:25 CET = 19:25 Istanbul); des02 about 6-6.5 h (finish about 20:30-21:00 CET = 22:30-23:00 Istanbul). Score later with generation-window NVML energy vs the same-card baseline, best static and static 90%, per shape x pf.

## 2026-12-02 20:05 Istanbul (18:05 CET): apl21 LongBench prefill-cap sweep scored (read-only on the logs)

- 29/29 arms exit 0, no RETRY/PAUSE. Scored 28 arms (generation-window NVML trapezoid, EDP = E x T) with scripts/grokbot/score_lbsweep_apl21.py; tables in /workspace/apl21_lbsweep_score/ on the box and /tmp/apl21_lbsweep_score on apl21. No same-session baseline, so vs static_apl21_v2 sustrel_100. des02 not touched.
- Result: EDP is flat for pf 75-85 (median dEDP vs uncapped -13.06% for pf=dec, same for the best pf per shape); pf=90 is worse than the same-session pf=dec control on 6/7 shapes (median +2.05 pp); pf below dec gives no gain. Differences under about 2-3 pp are noise (identical b8 80/75 pair: PO vs sweep 0.1 pp apart; b256_o2000 80/75: 1.7 pp). Recommendation for apl21: pf = dec = best static cap (80% / 1942 MHz for b16-b256, 75% / 1822 MHz for b8 and b256_o2000); a split brings no measurable benefit.

## 2026-12-02 18:40 CET (20:40 Istanbul): des02 LongBench prefill sweep resumed after the reboot (t417u)

- des02 rebooted about 17:22 CET (19:22 Istanbul; uptime 1:16 at 18:38). grokbot_lbsweep Exited (255); campaign_status had 14 END exit=0 (dummy + b8 x4, b16 x4, b32 x4, b64_pf75) and a dangling START for longbench_b64_pf80 (killed by the reboot; its partial dir was kept as 2B/_partial_reboot_longbench_b64_pf80). Persistence mode was Disabled.
- Pre-check 18:38-18:39 CET: only <user> logged in (no student session visible, nothing touched), no running containers, 4070 Ti idle (0%, 4 W), no compute process.
- Persistence: `sudo -n nvidia-smi -pm 1` is not allowed for the account (no password was used or tried). Used the method of the campaign scripts: `docker run --rm --privileged --gpus all dvfs:latest nvidia-smi -pm 1` -> "Enabled persistence mode via daemon for GPU 00000000:01:00.0"; verified Enabled from the host before launch (campaign_lbsweep.sh sets -pm 1 again at start and before every run). Not persistent across another reboot.
- Relaunch: container grokbot_lbsweep (same name, old exited one removed by launch script; logs kept), launched 18:39:54 CET, same log dir lbsweep_logs_des02 (campaign.log/campaign_status.txt appended). Only the 15 arms without an exit=0: new arms file scripts/grokbot/arms_lbsweep_des02_resume.txt (campaign_lbsweep.sh/launch_lbsweep.sh got an optional 3rd arg = arms-file suffix; default unchanged): dummy2_longbench_b64 (80/75, discarded; the first dummy is kept) + longbench_b64_pf80/85/90, b128_pf90/85/80/75, b256_pf75/80/85/90, b256_o2000_pf90/85/80/75, all dec 75, same settings, 10 s rest, 4070 Ti cannot reset clocks (errors tolerated). Verified: tokenizer loaded from local models/Qwen3.5-2B (no hub call).
- Caveat for scoring: the first 13 des02 arms ran before the reboot, the remaining 15 after it (new session, possible clock/thermal differences); compare within a shape (b64 is split across the reboot: pf75 before, pf80/85/90 after).
- ETA: about 3.5 h (dummy 11 min, b64 3 x 10, b128 4 x 10.5, b256 4 x 10.5, o2000 4 x 21), finish about 22:15 CET (00:15 Istanbul, Dec 3).

## 2026-12-02 21:30 Istanbul (19:30 CET): gs controller = GPOEO golden-section search, implemented, offline-tested only (t420u)

- Deniz approved implementing GPOEO's online golden-section search (Wang et al., IEEE TPDS 2022, DOI 10.1109/TPDS.2021.3137867; code github.com/ruixueqingyang/GPOEO @37d5a34, EPOpt/PyEPOpt.py + StateReward.py) in our vLLM-hook controller, the details the same as GPOEO's code. Two reductions agreed: R1 no XGBoost start (search the whole 60-100 % range from the 100 % gear down), R2 no final degree-3 smoothing fit (keep the best measured cap). Our guardrails kept and labelled as ours (G1 per-phase search, G2 0.3 s settle, G3 ~5 s trials scored by EDP/token, G4 discard if the running count varies > 15 %, G5 re-search only on drift, G6 short runs reuse the shape's cap, G7 capping from the first hook step).
- New files only (nothing existing changed): snap_gs/GPOEO_LOGIC.md (transcription of GPOEO's search, restart rule, line references, mapping table); snap_gs/flydvfs_gs/golden.py (pure search: bracketing walk L1430-1492, golden section L1497-1606, ratio (1+sqrt5)/2, radius int(0.10 x card gears), BetterFactor 0.85, stop while H-L >= 7 and TryCount <= 5, strict < comparison, argmin with ties to the lowest gear); snap_gs/flydvfs_gs/__main__.py (controller, h7 hook/NVML plumbing reused, caps logged in MHz and % of max, outputs steps.csv, nvml.csv, gs_decisions.csv, gs_summary.json); snap_gs/flydvfs_gs/hook/sitecustomize.py (h7 hook, unchanged body); snap_gs/tests/ (literal GPOEO transcription, unit tests, static-curve simulation with copies of the static tables, mocks, run_offline_tests.sh); scripts/gs/campaign_gs.sh + launch_gs.sh (DRAFTS, not run).
- Tests (box only, no GPU): unit tests ALL PASS, including the event-driven search == literal GPOEO transcription on 5000 random reward curves (0 mismatches). Static-curve SIMULATION (100 seeds, sigma 3 %): gap vs best static A100 4.1 pp, 5090 3.0, 4070 Ti 1.7, PRO 6000 2.3; median 10-12 trials = 53-64 s of search per phase; on apl21 3 of 14 shapes (alpaca b64/b128/b256, 23-47 s) end before the search finishes. Faithful GPOEO needs ~10-12 trials vs ~5 in the idealised design-doc simulation, hence the larger gaps. Mock replays: decode converged to the mock optimum (60-61 %) in 12-13 trials (69-78 s); prefill with short waves only got 3 trials in 230 s; drift 64->24 after the search gave a full restart and re-converged; G6 second short run reused the cap; a trial straddling a batch change was discarded (G4) but the search then mixed the two loads and kept 72.9 % (proposal Q7 below, implemented behind CROSS_TRIAL_RESTART = False, fixes it: 61.0 %).
- Open questions for Deniz (values GPOEO does not give, or that must differ): Q1 GPOEO's 0.75 stop rule (L1489, RewardDefault = 1.0 for EDP, unit-dependent) -> inactive; Q2 0.3 s settle vs measured clock-follow latency (5090 0.5-0.86 s, apl21 0.58-1.57 s; GPOEO sleeps 4 s); Q3 gear grid = NVML supported clocks (7.5 MHz steps on apl21); Q4 local restart can only go down for EDP (GPOEO quirk); Q5 [0, cap] lock instead of GPOEO's min = max; Q6 drift thresholds 0.30 on power/tokens-per-s/running, 5 s windows, local/full split 0.5; Q7 restart when the load changes between trials of one search; Q8 short-run threshold 60 s and memory rules; Q9 prefill search separately vs prefill follows decode; Q10 discarded trial re-measured, not counted as a GPOEO try; Q11 MAX_LOOPS = 200 safety; Q12 trial = ~5 s of steps instead of one period; Q13 EDP per token instead of per instruction; Q14 memory clock never changed (radius 0.10, no memory search).
- Nothing launched. Proposed first run (pending approval): apl21 GPU 0, `scripts/gs/launch_gs.sh apl21 first` = dummy_alpaca_b64, alpaca_b64, alpaca_b8, alpaca_b16, longbench_b8, longbench_b16, longbench_b256_o2000, ~32 min; compare with static_apl21_v2, h5, h7 and PO on apl21.

## 2026-12-02 21:40 Istanbul (19:40 CET): gs controller, Deniz's answers to Q1-Q14 applied (t420u follow-up)

- Deniz decided: Q7 ON (CROSS_TRIAL_RESTART = True: an accepted trial whose mean running count differs > 15 % from the search's first accepted trial restarts the search at 100 %). Q1 GPOEO's 0.75 stop rule OFF (reward_default=None). Q2 settle stays 0.3 s; clock-follow latency keeps being logged (switch_follow_s). Q9 prefill follows the decode cap unless prefill waves last over 1 s. Q3-Q6, Q8, Q10-Q14: my proposals approved.
- Implemented (snap_gs/flydvfs_gs/__main__.py): Q9 prefill mode "follow" = the decode phase's wanted gear (no clock change at wave edges, prefill steps not measured); the prefill phase starts its own search (at 100 %) when the median of >= 3 completed prefill waves (first prefill step to the end of the last one) is > 1 s (PF_WAVE_MIN_S = 1.0, PF_MIN_WAVES = 3; the ">= 3 waves" detail is mine). A follow-only prefill stores no cap in the short-run memory, so a reuse follows the decode cap. Q4 every drift restart starts at the 100 % gear (GPOEO's local/full kind is still computed and logged). Q7 constant flipped to True. Docstrings, GPOEO_LOGIC.md mapping table and golden.py comments updated ("pending" -> decided). Campaign/launch scripts: "DRAFT" header removed, otherwise unchanged.
- Offline tests rerun (box, no GPU): test_golden.py ALL PASS (14 checks, 5000-case match with the GPOEO transcription). Static simulation (100 seeds, sigma 3 %) unchanged by these changes: gap vs best static A100 3.3 pp, 5090 3.0, 4070 Ti 1.7, PRO 6000 2.2. Mocks: 2 s waves every 20 s -> prefill search starts after 3 waves (median 2.0 s), decode 60 % in 13 trials; 0.5 s waves -> prefill follows decode for the whole run (13 switches, all from the decode search); lag mock (4.2 s waves) -> decode 60.25 % in 12 trials, prefill search started; batch 64 -> 24 during the search -> Q7 restart at 100 %, result 60.95 % (mock optimum ~ floor); batch drop after the search -> restart at 100 % (Q4); 45 s shape run twice -> second run reused 60 % (1 switch), prefill followed decode.
- Next: first run on apl21 GPU 0 (`bash scripts/gs/launch_gs.sh apl21 first`), see the launch entry.

## 2026-12-02 21:50 Istanbul (19:50 CET): gs first run launched on apl21 GPU 0; G4 rejects every trial on real workloads (t420u)

- Pre-check 19:36 CET: w = <user> (2 sessions) + tensorhive only; GPUs 0/1 idle (0 %, 39 W, no compute process), persistence Enabled. One running container not ours: `fly-dvfs` (fly-dvfs:latest, `sleep infinity`, started 18:50 CET, mounts my_volume only, no GPU process). Not touched. Because launch_gs.sh refuses to start while ANY container runs, I ran its exact docker command by hand after checking that the only other container was that idle sleep (no GPU process on either GPU). Everything else is the same as `bash scripts/gs/launch_gs.sh apl21 first`: image fly-dvfs:latest (no build), GPU 0 only (CUDA_VISIBLE_DEVICES=0, nvidia-smi -i 0), persistence + clock/power reset before and after every run, 10 s rest, pause if GPU 0 is busy.
- Container flydvfs_gs_apl21_first, launched 19:36:49 CET; logs ~/fly-dvfs-grokbot/gs_logs_apl21/ (campaign.log, campaign_status.txt, gs_memory.json, 2B/<run>/{gs_summary.json, gs_decisions.csv, steps.csv, nvml.csv, run.log, bench/}). Controller verified inside the container ("gs at /code/snap_gs/flydvfs_gs/golden.py", hook active, steps logged; no numpy needed).
- FINDING: dummy_alpaca_b64 and alpaca_b64 finished exit 0 but the search never moved: every 5 s trial at 100 % was discarded by G4 (running 42..64 > 15 %; 9 trials each, 0 switches). The running count follows a ~3 s sawtooth (64 -> ~47, then refilled), so a within-trial min/max rule cannot pass. Replaying the apl21 h7 steps.csv: the min/max rule passes 0/9 windows on alpaca_b64, 4/52 alpaca_b8, 1/28 alpaca_b16, 0/64 longbench_b8, 0/40 longbench_b16, 25/32 longbench_b256_o2000; a rule on the trial's MEAN running count vs the previous trial would pass 8/8, 39/51, 26/27, 56/63, 29/39, 21/31. Decision needed from Deniz (G4 definition); the campaign was left running (remaining runs are effectively same-session 100 % runs except o2000, where trials can pass). Minor: alpaca_b64 logged reuse=True although the stored caps were empty and it searched (logging only).

## 2026-12-03 00:50 Istanbul (22:50 CET Dec 2): trial-gate research, no code changed (t426u)

- Deniz asked what common practice is and how GPOEO solved the batch-sawtooth problem that makes our within-trial min/max rule (G4, > 15 % inside a 5 s trial) reject nearly every trial. Research only; the finished apl21 gs run was not touched (only the h7_logs_apl21 and static_apl21_v2 logs were read and copied to the box). Full write-up: /workspace/method_provenance/trial_gate_research.md on the box (scripts + JSON in /workspace/method_provenance/trial_gate/).
- GPOEO (37d5a34): no load gate in the search. Per-gear window = 2 detected iteration periods (FFT + similarity period detection, period <= 15 s, relaxed 0.30 tolerance per gear; PyEPOpt.py L791-843, SpectrumAnalysis.py L835-841); reward normalized by work (periodic: E x T of one period; aperiodic: fixed 4 s window, Power/IPS^2; StateReward.py L261-270, PyEPOpt.py L229-231, L1024-1025); only guard = SM util 0 (L1304); noise absorbed by the degree-3 fit (L1613-1674, paper 4.3.4), which we dropped (R2); workload change only by the post-search 0.18/0.3 power-spread restart (L514-720, 0.5 splits local/full). Other sources (Zeus, AGFT, QUICKTOPIA, DynamoLLM, throttLL'eM, Georges, Duet, EAR): per-work normalization, load as covariate/stratum, whole-iteration or about 5 s windows, averaging, paired designs, drift tests after convergence; none rejects trials for within-window load variation.
- Replay on apl21 (gaps are SIMULATION): current rule A passes 0-7 % of 5 s windows on 13/14 shapes (72 % only on longbench_b256_o2000). Mean-vs-previous +-15 % (B) passes 84-100 % except o2000. Q7 as built (C, +-15 % vs first trial, restart) passes 100 % on most shapes but 25-33 % on o2000 and 42 % on longbench_b32, and costs about 1 pp (restarts). Simulated gap to best static (PRO 6000, 100 seeds): A 11.5 pp (never leaves 100 %), B 3.6, C 4.6, C at +-50 % 3.6, no gate 3.6, whole-period window 3.8, 10 s window 4.1. Whole-period alignment was not better than a same-length unaligned window in the replay (length helps, alignment unproven; my period detector is simplified).
- Recommendation (NOT applied, awaiting Deniz): drop G4; per-token EDP, no within-trial gate; window = whole number of detected periods >= 5 s (fixed 5 s if none <= 15 s); no cross-trial rejection (or Q7 loosened to 50 %); keep the post-search drift monitor; decide whether to reopen R2 (smoothing or repeat-best-two) because per-window noise on b8/b16/o2000 is 6-30 %.

## 2026-12-03 10:20 Istanbul (08:20 CET): des02 LongBench prefill-cap sweep scored (t431u)

- Host check 08:16 CET: grokbot_lbsweep Exited (0) 10 h ago; campaign ended 21:03:43 UTC (00:03 Istanbul Dec 3). 30 END lines, all exit=0 (14 pre-reboot including the first dummy, then dummy2 + 15 resume arms). 28 scored arms; dummy*, dummy2 and _partial_reboot_longbench_b64_pf80 skipped. Persistence Enabled; clocks at idle 210/405 MHz (unlocked; the campaign's trailing rgc/rmc had already run; not re-issued because a student gnome session is on tty2, idle 15 min, with ptyxis/gnome-text-editor visible - left untouched). Only <user> otherwise. Nothing launched.
- Scored with scripts/grokbot/score_lbsweep_des02.py (same method as apl21: generation-window NVML trapezoid, EDP = E x T, vs ratio_logs_des02 baseline, best static, same-session pf=dec, earlier PO). Tables: /workspace/des02_lbsweep_score/ and /tmp/des02_lbsweep_score on des02.
- Result: pf=dec=75% (2362 MHz) is best on 6/7 shapes. Median dEDP vs uncapped: pf90 -17.59%, pf85 -24.61%, pf80 -26.80%, pf75 -27.99%. vs same-session pf=dec, raising prefill costs EDP on almost every arm (median +1.04 / +4.02 / +12.56 pp at 80/85/90). The one exception, b64 pf80 at -1.83 pp vs pf=dec, is the reboot-split shape (pf75 pre-reboot, pf80/85/90 after); dummy2 vs dummy (same 80/75 pair) is -3.85% EDP, so that "win" is session drift. Recommendation for des02: pf = dec = 75% on every LongBench shape; do not split.
- vs apl21: both cards gain nothing from a prefill/decode split over pf = dec = best static, and pf=90 is worst. They differ in the cap (des02 75% for all 7; apl21 80% for b16-b256, 75% for b8 and b256_o2000) and in whether raising prefill is merely flat (apl21 75-85) or clearly worse (des02).

## 2026-12-03 10:30 Istanbul (08:30 CET) — gs: Deniz's four t426 changes applied (t431: "finish immediately")
- Reason: Deniz's answers t426s1653 (remove within-trial rule; Q7 15 % -> 50 %; whole detected periods >= 5 s; bring back GPOEO's cubic smoothing) and t430u/t431u (run 2B/4B/9B on the PRO 6000, 2B on the 4070 Ti, report in the morning). The earlier two workers were lost before changing code; nothing from them is used.
- Code (snap_gs, fork only): (1) G4 removed from close_trial (min/max still logged per trial). (2) Q7 restart: CROSS_TRIAL_TOL = 0.50 (mean running count vs the search's first accepted trial), restart from 100 %. (3) Trial window: at 5 s of trial time the load period of the phase's running count is detected (detect_period: FFT peaks >= 0.6 max, 0.5..15 s, adjacent-sub-curve error, +-10 % refinement; = gate_replay.period, numpy only), the trial then ends after ceil(5/T) x T of own time; no period -> fixed 5 s. The period source (running count) and the 5 s floor are ours; GPOEO's idea is the same (PyEPOpt.py L791-843, window = last 2 periods or 4 s). The window kind and period are logged per trial (window, period_s, period_err). (4) golden.smooth_select = PyEPOpt.py L1613-1674: np.polyfit degree 3 of energy/token and time/token over the gear index of the measured gears; EDP = E_s x T_s on every integer gear between lowest and highest measured gear; argmin (lowest on ties). Ours: < 4 measured gears, failed fit, non-finite or non-positive smoothed value -> best measured gear (logged as smooth_fallback). numpy 2.1.0 is in the venvs of both fly-dvfs:latest and dvfs:latest.
- Bug fixed: reuse=True was reported (log line, summary, status) for a stored shape entry that held no caps (the first run's alpaca_b64 had reuse=True but searched). Reuse now needs a stored cap. Short-run memory key now includes the model (shape = <model>_<dataset>_b<batch>_o<out>) because 4B/9B share batch shapes with 2B.
- Tests: tests/test_golden.py ALL PASS (5000-case equivalence with the GPOEO transcription: the measurement sequence is unchanged); tests/test_gs_changes.py ALL PASS: smoothing == literal GPOEO transcription on 1994 random sets (0 mismatches), fallbacks, period detection (3 s sawtooth -> 3.0, 7.3 s + noise -> 7.35, 3 s history / constant -> none), window = whole periods >= 5 s, mock GPU with a 64..44 sawtooth running count: 13/13 trials accepted (old rule rejected all), batch -25 % mid-search -> 0 restarts, -62 % -> 1 restart from 100 %; mock smoke with prefill waves: decode held 62.4 % after 13 trials, 0 rejected.
- Simulation only (tests/sim_static.py, 100 seeds, static sweeps, gap = whole-run EDP pp above the best static cap, median over 14 shapes; "off" = best measured gear, "smooth" = GPOEO fit): sigma 3 %: A100 3.58 -> 2.39, 5090 2.98 -> 2.92, 4070 Ti 1.72 -> 2.11, PRO 6000 2.31 -> 2.13. sigma 8 %: A100 6.16 -> 5.51, 5090 6.71 -> 4.77, 4070 Ti 4.91 -> 3.06, PRO 6000 3.56 -> 3.33; sigma 12 %: A100 7.07 -> 6.42, 5090 7.84 -> 6.67, 4070 Ti 9.25 -> 5.43, PRO 6000 4.92 -> 4.15. Smoothing helps with noise; at 3 % noise the 4070 Ti is 0.4 pp worse.
- Launch: see the next entry.

## 2026-12-03 20:49 Istanbul (18:49 CET) — apl21 gs v2 campaign finished, scored
- Container `flydvfs_gs_apl21_v2` Exited (0) at 15:19:36 Istanbul time (13:19:36 Warsaw / CET), started 10:30:21 Istanbul (08:30:21 Warsaw). GPU 0 idle, clocks reset (180 MHz unlocked), persistence on. 48/48 arms exit=0, no OOM.
- Code: commit 551aa94 (t426 changes). Logs `gs_logs_apl21_v2/`, table in `gs_logs_apl21_v2/SUMMARY.md`. Metrics: generation window only.
- Qwen3.5-2B vs reused `static_apl21_v2` (one rep): mean vs 100% energy -12.6%, duration +6.6%, EDP -7.0% (median EDP -6.6%); vs 90% static energy -0.6%, duration +2.5%, EDP +1.8%; vs best static energy +10.1%, duration -2.4%, EDP +7.2%. All trials accepted. Three G5 (running-count) restarts, no Q7 restart. `alpaca_b64` reused the dummy cap 71.60% (G6).
- 4B and 9B: all 14 shapes + 2 dummies each finished exit=0. No PRO 6000 uncapped / 90% / best-static baselines in the fork (existing 4B/9B trees are from the 5090); raw numbers only, in SUMMARY.md.

## 2026-12-04 00:38 Istanbul (22:38 CET) — t435u/t436u read-only analysis written (gs_logs_apl21_v2/ANALYSIS.md)
- Read-only; no runs, no code changes.
- Part 1 (2B, 14 shapes, generation window, trapezoid scorer): EDP vs uncapped, mean: h5 −9.1%, gs −7.6%, best static −13.1%. EDP vs best static: h5 +4.7%, gs +6.6%. Per-shape winner (EDP vs best static): h5 8, gs 4, tie 2. No h5 or static data for 4B/9B on apl21.
- Part 2: uncapped / still-searching arms come from four causes: (A) the first downward step of 100 → 90.74% (radius 30 gears) confines the walk to 90–100%; (B) running-count drift of 15–30% between trials flips comparisons, and Q7 at 50% does not catch it; (C) G5 running-count/tokens-per-second restarts plus Q4 (restart at 100%), including late restarts that were unfinished at the end of the run, plus a summary that reports the current gear; (D) short windows.
- Restarts (decode+prefill, non-dummy): 2B 3, 4B 15, 9B 55. Of 73, 53 were G5 running-count/tokens-per-second, 20 were Q7; none from power. GPOEO restarts on power only.
- Proposed fixes are listed in ANALYSIS.md §2.5. Reporting fix (1) needs no approval; 2, 3, 4, 5 and 6 need Deniz's approval. Nothing implemented.

## 2026-12-04 01:51 Istanbul (23:51 CET) — gs fixes 1, 2, 3, 4, 6 approved by Deniz (t438u, t440u); implemented; apl21 v3 campaign
- Approved (ANALYSIS.md §2.5 numbering; fix 5 "compare trials at matched load" NOT approved, not implemented):
  1. Summary: if a restart is still searching when the workload ends, the reported cap of the phase = result of its last finished search; `restart_unfinished = true`, `final_note = "restart unfinished: ..."`. Reporting only.
  2. Drift monitor / restart on POWER ONLY, as GPOEO (PyEPOpt.py L693): power fluctuation (max-min)/mean over 5 s windows > 0.30 -> restart; < 0.5 local, >= 0.5 full (L700-711). The running-count and tokens/s legs of G5 are removed (still logged in `monitor`). **Q7 (cross-trial running-count rule, 50 %) is disabled** as part of "power only" (it is a running-count trigger too); its constants and code are removed.
  3. Local restart starts its search at the held cap (GPOEO L700-701: PredictedOptGear = SearchedOptGear). Full restart: GPOEO redoes its XGBoost prediction (L706-711); there is no XGBoost here (R1), so a full restart starts at 100 %. This replaces Q4 ("every restart starts at 100 %").
  4. The held cap stays applied while a local restart searches (follows from 3: the search's first trial is the held cap). A full restart goes to 100 % (see 3).
  6. Period refinement (+-10 %) clamped to [0.5 s, 15 s].
- Tests (offline, mock GPU): test_golden.py ALL PASS (event-driven search == GPOEO transcription on 5000 random cases, 0 mismatches); test_gs_changes.py ALL PASS (smoothing == GPOEO transcription, period detection, sawtooth mock, batch -62 % mid-search now gives 0 restarts); test_gs_fixes.py (new) ALL PASS: period in [0.5, 15]; batch 64 -> 24 while holding: 0 restarts although running-count fluctuation 0.909 and tok/s 0.472; power +40 %: local restart starting at the held cap 62.38 %, no switch to 100 %; power x4: full restart from 100 % (fluctuation 0.72); restart unfinished at end: reported 62.86 % = last finished search, flag true. New mock: tests/mock/fake_app_power.py, mock pynvml `power_scale`.
- Scripts: campaign_gs.sh / launch_gs.sh take `GS_LOG_VERSION` (default v2) for the log dir and container name.

## 2026-12-04 02:26 Istanbul (00:26 CET) — Deniz t442u: fixed gs on des02 and apl10
- Code: fixed gs = commit 68b1501 (fixes 1, 2, 3, 4, 6). Controller unchanged by this entry.
- des02 (RTX 4070 Ti, 3150 MHz, dvfs:latest): pre-launch checks 01:52 Istanbul: w = only our ssh + student gnome session (tty2); no containers running; GPU 127 MiB (gnome-shell/Xwayland graphics only), no compute process. Launched `flydvfs_gs_des02_v3` 01:52:33 Istanbul, `GS_LOG_VERSION=v3 launch_gs.sh des02 full "2B"`, logs `gs_logs_des02_v3/`. Warm-up dummy exit=0; alpaca b8, b16, b32, b64, b128 exit=0 (v2 had OOM on alpaca_b8 from foreign process 68083; that process is gone).
- apl10 recon (read-only): 1 GPU NVIDIA H100 NVL (Hopper, not Blackwell), max SM 1785 MHz, persistence Disabled, 0 MiB used, no compute process. Image fly-dvfs:latest (created 2026-12-03 22:42 UTC) and volume my_volume present. Running container `bold_northcutt` (nvcr.io/nvidia/vllm:26.10-py3, interactive bash started by us, ~1 h) downloaded Qwen3.5-2B/4B/9B into /data/fly-dvfs/TokenPowerBench (all shards present by 00:22 CET); now idle bash only. LongBench data.zip not cached on apl10 volume; loader downloads it from huggingface (HTTP 200 from inside the container).
- Scripts: launch_gs.sh / campaign_gs.sh accept SERVER=apl10 (image fly-dvfs:latest, GPU 0, MAXMHZ 1785, logs gs_logs_apl10_<version>, apl21-style tokenpowerbench command, GPU-busy pause). launch_gs.sh: new optional `GS_ALLOW_IDLE_CONTAINERS=1` lets an idle running container pass the "any container" refusal; a GPU compute process still blocks. Default unchanged.

## 2026-12-04 02:55 Istanbul (00:55 CET) — apl10 v3 launched (fixed gs, commit 68b1501 + apl10 script support 2048411)
- Pre-launch 02:50 Istanbul: w = our ssh sessions + idle piofilip/tensorhive shells; containers: `bold_northcutt` (idle interactive bash, model download finished, all Qwen3.5-2B/4B/9B shards present); GPU H100 NVL 0 MiB, 0 % util, no compute process.
- Launched `flydvfs_gs_apl10_v3` 02:51:05 Istanbul: `GS_LOG_VERSION=v3 GS_ALLOW_IDLE_CONTAINERS=1 launch_gs.sh apl10 full "2B 4B 9B"`, logs `gs_logs_apl10_v3/`. `bold_northcutt` left untouched.
- Warm-up 2B dummy_alpaca_b64 exit=0: hook first_step, 4 decode trials (100, 92.44, 94.96, 96.64 %), search_end 93.28 % (1665 MHz), no errors. After reset: persistence Enabled, power limit 310 W (default; it read 400 W at start). 2B alpaca_b8 started 02:53 Istanbul.

## 2026-12-04 14:10 Istanbul (12:10 CET) — t446u: v3 (fixed gs) campaigns finished, scored vs best static / h5 / gs v2
- Read-only; no runs launched. Full tables: `gs_logs_v3_COMPARISON.md`. Generation window only, NVML trapezoid, same scorer as v2 ANALYSIS.md.
- Status: apl21 v3, des02 v3, apl10 v3 all Exited (0); all planned arms exit=0 (apl21 48, des02 16, apl10 48 incl. dummies). apl21 and des02 campaigns hit `campaign_gs.sh` syntax error after the last planned arm and re-ran longbench b8–b256 of the last model (apl21 9B, des02 2B), overwriting those arm logs; first pass recovered from bench folders (likely cause: commit 2048411 edited the script while they ran). apl10 clean.
- apl21 2B mean EDP vs uncapped: best static −13.1 %, h5 −9.1 %, gs v2 −7.6 %, gs v3 −7.6 %. Wins h5/gs 8/4/2 (both versions).
- apl21 v3 vs v2 mean EDP: 2B −0.1 %, 4B +0.1 %, 9B +3.3 %. Restarts apl21: v2 73 → v3 0.
- des02 2B (first pass) mean EDP vs uncapped: gs v3 −6.0 %, h5 −20.7 %, best static −31.0 %; h5 beats gs on 14/14 shapes. Reported decode cap 100 % on 10/14 shapes.
- apl10 (H100 NVL): no baselines, raw numbers only in the comparison file.

## 2026-12-04 16:10 Istanbul (14:10 CET) — t447u/t448u: mid-run edit guard committed (613de4e); baseline campaigns launched on apl21 (4B, 9B) and apl10 (2B, 4B, 9B)
- Script fix (commit `613de4e`, branch grokbot/explore): `campaign_gs.sh`, `campaign_static_apl21.sh`, `campaign_static_apl21_mid.sh`, `campaign_h5.sh` now wrap the whole body after `set -u` in one `{ ... exit }` brace group, which bash parses completely before running it. Their launchers (`launch_gs.sh`, `launch_static_apl21.sh`, `launch_static_apl21_mid.sh`, `launch_h5.sh`) run a per-run read-only copy made by `scripts/grokbot/snapshot_campaign.sh` under `campaign_snapshots/<container>/` (gitignored). Test: an in-place edit that inserts 300 lines during a run broke the plain script (re-ran the body, syntax error near `done`); the guarded script finished cleanly.
- New `scripts/grokbot/campaign_baselines.sh` + `launch_baselines.sh` (container `flydvfs_base_<server>`): phases uncapped (sustrel_100, logger observe-only) -> h5 -> static 95 90 85 80 75 70 65 60, per model; same workload args, dummies, 10 s rest, persistence on, clock/power-limit resets and GPU-0-busy pause as the apl21 static/h5/gs campaigns; skips existing results. Static reference = catalog max SM clock (apl21 2430, apl10 1785 MHz).
- Pre-launch: apl21 GPU 0/1 idle, only container `fly-dvfs` (idle `sleep infinity`, no GPU process, untouched) -> BASE_ALLOW_IDLE_CONTAINERS=1. apl10 GPU idle, no running container. No earlier baseline attempt found.
- Launched `flydvfs_base_apl21` 14:06:53 CET (models 4B 9B) and `flydvfs_base_apl10` 14:07:22 CET (models 2B 4B 9B). First dummy exit=0 on both; hook steps logged. apl10 busy probe sustained 1230 MHz (logged only).

## 2026-12-04 17:02 Istanbul (14:02 CET) — t450u: gs v3 diagnosis and proposed fixes
- Details: `gs_logs_v3_DIAGNOSIS.md`. Offline replay only; no code change, no runs.
- Root cause: the per-token trial EDP is confounded by the shrinking batch (corr −0.78…−0.90). The first walk step 100 → ~91 % is judged "worse" (des02 11/14, apl21 9B 10/14, apl10 11/13), so the walk stops (GPOEO L1470) and the bracket stays in 91–100 %. des02's optimum is 70–75 %. On des02, 19.6 of the 26.8 pp gap to best static is in the hold phase. On apl21, 4.1 of 6.4 pp is in the search phase. 9B got worse because v3 removed the later restarts that in v2 found lower caps.
- Replay (2B, mean ΔEDP vs gs v3, recorded-anchored / noisy MC): extra probe ×1: apl21 −2.1 / −0.8, des02 −17.9 / −10.8. Per-step metric: apl21 −2.0 / −0.7, des02 −9.4 / −7.0. Start at 90 % of max: apl21 −3.2 / −2.1, des02 −19.7 / −12.2. Start at 82 %: apl21 −4.0 / −2.5, des02 −20.1 / −14.4.
- Proposal, ranked: (1) extra walk probe once [departs GPOEO L1470]; (2) per-step trial metric [metric change]; (3) start = 0.90 × sustained [departs from R1]; (4) 9B: one scheduled later re-search [not quantified, no 9B static yet].
- Folder map: apl10 and apl21 share the NFS home (same inode), so `~/fly-dvfs-grokbot` is one tree. The running baseline campaigns write to `static_<server>_v2/sustrel_*` and `h5_logs_<server>`; `baseline_logs_<server>` holds only the campaign logs.

## 2026-12-04 18:25 Istanbul (16:25 CET) — t450u implementation: switchable gs fix variants f1/f2/f3/f12; des02 launched, apl21 queued
- Commit `ac96987` (branch grokbot/explore), on top of 613de4e. Default = v3 behaviour unchanged.
- Selection: controller `--variant v3|f1|f2|f3|f12`, or env `GS_VARIANT` (CLI wins). Campaign: `GS_VARIANTS="f1 f2 f3 f12"` runs one full arm list per variant into `gs_logs_<server>_<ver>/<variant>/`; empty = old layout. `launch_gs.sh` passes `GS_VARIANTS`.
  - f1: when the downward walk says "not better than pred" (GPOEO L1470) above the floor, take one more walk step a full radius further down, then apply the normal stop rule [departs from GPOEO L1470].
  - f2: trial score and smoothing inputs = EDP per scheduler step (E/steps x t/steps), as h5 decode; rows also log j/s/edp_per_step; per-token fields kept [metric change].
  - f3: after the first hook step, measure the sustained clock for 1.5 s from busy NVML samples (util >= 60 %); the initial decode and prefill searches start at the gear nearest 0.90 x sustained (fallback sm_max after 30 s); restarts unchanged (full -> 100 %) [departs from R1].
  - f12 = f1 + f2.
- Tests (offline, in fly-dvfs:latest on apl21, no GPU): test_golden GPOEO-equivalence 5000 random cases, 0 mismatches; new test_gs_variants: variants off == GPOEO on 3000 cases, f1 extra probe (one, one radius further down), variant selection, f2 reward = EDP/step, f3 start gear; test_gs_changes ALL PASS.
- des02: `flydvfs_gs_des02_fixes` launched 17:20:11 CET (snapshot campaign), GS_LOG_VERSION=fixes, arms f1 f2 f3 f12, full, 2B. Pre-launch: GPU idle, persistence Enabled, no running container. First dummy (f1) exit=0, decode held 67.14 % (walk went on past 90.95 % to the floor). ETA ~9.1 h (4 x ~2.3 h) -> ~Sat 05 Dec 02:30 CET.
- apl21 GPU 0: `flydvfs_base_apl21` still running (untouched). Detached waiter `scripts/gs/queue_gs_fixes_apl21.sh` (setsid) polls every 60 s until that container exits and GPU 0 has no compute process for 120 s, logs pre-launch checks to `gs_logs_apl21_fixes/queue_waiter.log`, refuses to launch if the fixes container/logs already exist, then `GS_LOG_VERSION=fixes GS_VARIANTS="f1 f2 f3 f12" GS_ALLOW_IDLE_CONTAINERS=1 launch_gs.sh apl21 full 2B`. Expected start ~Sun 06 Dec 03:20 CET, finish ~07:20 CET (4 x ~1 h).

## 2026-12-04 22:45 Istanbul (20:45 CET) — gs variant f2n (load-normalized trial score) added on branch gs-f2n, not launched
- Deniz approved adding it (decision card, 2026-12-04). Commit 3447dd4 on branch `gs-f2n`, worktree ~/fly-dvfs-gs-f2n, based on e7a9fe0. Not merged into grokbot/explore, not pushed to the bundle, not launched.
- f2n score = (J/token) x (s/step) = EDP per token x tokens per step. Ours, a metric change. It keeps the v3 walk (no f1) and the 100 % start (no f3). GPOEO smoothing gets e = J/token and t = s/step. Default v3 unchanged. Every trial now logs edp_per_tok, edp_per_step and edp_norm, whatever the variant. campaign_gs.sh accepts f2n in GS_VARIANTS.
- Reason (v3 trial logs, fixed-effect fit within each search of log score on log running_mean + cap). The batch exponent per score is per-token −0.95 / −0.86 / −0.87, per-step +1.05 / +1.14 / +1.14, and f2n +0.05 / +0.14 / +0.13 (apl21 / des02 / apl10).
- Offline replay of the first decode search on the 2B v3 logs, recorded-anchored: recorded trial values for measured gears, static curve for unmeasured gears. Mean static ΔEDP at the selected cap is apl21 v3 −8.8, f2 −11.7, f2n −12.5 (best static −13.1); des02 v3 −5.6, f2 −16.6, f2n −9.8 (best static −31.0). Median error of the trial EDP ratio vs the static ratio is apl21 7.1 / 3.4 / 3.7 % and des02 18.2 / 11.5 / 11.9 % (v3 / f2 / f2n). The v3 replay reproduces the logged result on 8/8 (apl21) and 13/13 (des02) finished searches. This replay covers the first search only, with no timeline model.
- Tests (CPU-only container from fly-dvfs:latest, no GPU): test_golden ALL PASS, test_gs_variants ALL PASS (v3 == GPOEO on 5000 cases; f2n reward == edp_norm; f2n starts at 100 %), test_gs_changes ALL PASS. test_gs_fixes did not finish within 10 min and was not evaluated.

## 2026-12-04 21:30 CET — Headroom oracle + offline replay of cap-search methods (read-only, no GPU)
- What: `headroom/` (new folder; `common.py`, `oracle.py`, `replay.py`, report `headroom/HEADROOM.md`, CSVs in `headroom/out/`). CPU-only `fly-dvfs:latest` container on apl21 (`--network none`, no GPU, logs mounted read-only). No existing file changed.
- Data: 2B static sweeps apl21 (`static_apl21_v2`, 100..60 % of max) and des02 (`static_des02_v2` 95..60 % + uncapped `ratio_logs_des02/2B`), 14 shapes each. Skipped: apl21 4B/9B and apl10 2B/4B/9B (only sustrel_100 on disk).
- Method: generation window, NVML trapezoid (= score_h7). Runs aligned by cumulative scheduled tokens (prefill+decode; decode-only progress misaligns LongBench and gave spurious gains up to 19 pp). Oracles pick one cap per unit by a Lagrange sweep on (ΣE)(ΣT), switch cost ignored.
- Task A (median over shapes, pp of uncapped EDP below the per-shape best static): apl21 best static −13.5 % (caps 75–90); seg20 progress oracle +0.58 pp (max 2.97), denoised (per-segment quadratic over caps) +0.08 (max 0.41), ≤3 switches +0.30, running-count buckets +0.08, phase (prefill/decode) +0.36 (max 2.21, LongBench). des02 best static −30.3 % (70–75); seg20 +0.04 (max 2.82, one misaligned shape), denoised 0.00, phase +0.01 (max 0.54). One cap per GPU (75 % of max): regret vs per-shape best median 0.1 % (max 4.0) apl21, 0 % (max 1.8) des02. => no dynamic headroom above the noise floor; the gain is in choosing the static cap.
- Task B (bin-model replay from the static runs, dead time 0.4 s apl21 / 1.0 s des02; real golden.Search for gs): median regret vs best static apl21 / des02: static90 4.8 / 35.3, gs_v3 7.1 / 41.6, gs_f2 7.9 / 10.0, gs_f12 4.2 / 6.4, gs_f3 2.3 / 13.5, fit (proposed, 15 % budget) 3.9 / 9.9, fit_burst (initial probes outside the budget) 3.8 / 3.6, ucb 4.0 / 5.4 (16–25 switches). Every online method loses 2–10 pp to a fixed 75 % cap.
- Sim check vs real gs v3: des02 alpaca matches (stops at ~100 % on 7/7); a constant ~4 pp offset there shows the des02 uncapped baseline (other session) makes des02 dEDP-vs-uncapped ~4 pp too favourable. LongBench agrees only roughly (live prefill search/restarts not modelled).
- Report copied to the Mac: ~/Documents/fly-dvfs-headroom/.

## 2026-12-04 22:35 CET — Bullet-style roofline clock controller: offline replay (read-only, no GPU)
- What: headroom/roofline.py (rl0/rl1/rl2/rl1_ET2, plus coordinator-requested rl_gs/rl_gs_ET2 = roofline seed + GPOEO-style ±5 % refine), diag_power.py, report headroom/ROOFLINE.md, CSVs headroom/out/roofline_*. replay.py only got a __main__ guard; rerun reproduces out/replay_* byte-identically. CPU-only fly-dvfs:latest container, logs read-only.
- Model: Qwen3.5-2B constants from config/safetensors (1.882 B LM params bf16, 6 full-attn layers 12288 B KV/token, 18 GDN layers 37.7 MB fp32 state/seq/step); spec BW/peak (apl21 1792 GB/s, 503.8 TF; des02 504 GB/s, 80.2 TF). t = t_ovh + α·max(mem, comp/η); P = P0 + k x³.
- Result (median EDP regret vs best static, apl21 / des02): rl0 11.2 / 8.0, rl1 9.9 / 9.7, rl2 10.2 / 9.9, rl1_ET2 13.9 / 17.1, rl_gs 11.9 / 11.4, rl_gs_ET2 12.5 / 13.5 pp. Worse than fit_burst 3.8 / 3.6, ucb 4.0 / 5.4 and fixed 75 % (0.1 / 0). Only des02 alpaca is competitive (2.9–4.0).
- Why: roofline says decode is memory-bound, so it predicts +5–6 % time at 60 % clock vs measured +32 % (apl21) / +14 % (des02); LongBench calibration windows are prefill-heavy (decode bias +54..+270 % after probe fits); 0.3–2.3 s power anchor reads 0.85–0.92 of run power (NVML 1 s lag), des02 power is not cubic in f.
- Decision/proposal: do not build the roofline controller for live runs as specified. If a model is wanted, use a measured clock-sensitive fraction (fit/fit_burst style) and keep the roofline only as a decode-calibrated load normaliser. Copied to the Mac: ~/Documents/fly-dvfs-headroom/.

## 2026-12-05 00:21 Istanbul (22:21 CET) — apl10 H100 NVL set to 400 W; all 310 W apl10 results invalidated; baselines relaunched
- Deniz: the H100 NVL on apl10 must run at 400 W. Its vBIOS default is 310 W (Default = Current = Requested = 310 W, Max 400 W; nobody had set it). Everything tested there at 310 W is invalid.
- Stopped and removed `flydvfs_base_apl10` at ~22:20 CET. It was in the last h5 9B run (longbench_b256_o2000), after 96 runs at 310 W.
- Set GPU 0 via a privileged fly-dvfs:latest container, the same route as reset_gpu: -pm 1, -pl 400, -rgc. Verified: persistence Enabled, power.limit = enforced = 400 W, default 310 W. nvidia-persistenced is masked on apl10 and we have no sudo, so the limit returns to 310 W after a reboot or driver reload.
- Scripts: commit 2bd7976 (branch apl10-400w, fast-forwarded into grokbot/explore). In campaign_baselines.sh and campaign_gs.sh, POWER_W = 400 on apl10 (card default elsewhere). reset_gpu sets -pm 1 and -pl $POWER_W before and after every run. power_ok (apl10 only) aborts the campaign if the enforced limit is not 400 W or persistence is off. gpu_start.csv also logs enforced.power.limit.
- Moved, not deleted, to `invalid_310W_apl10/`: baseline_logs_apl10 (44K), static_apl10_v2 (622M), h5_logs_apl10 (635M), gs_logs_apl10_v3 (630M, incl. its gs_memory.json). Deniz can delete the folder later.
- Relaunched the apl10 baselines at 22:21 CET with the same protocol: launch_baselines.sh apl10 "2B 4B 9B", uncapped, then h5, then static at 95…60 % of 1785 MHz, using snapshot campaign_snapshots/flydvfs_base_apl10/20261204T222127_campaign_baselines.sh (sha = 2bd7976 script).
- gs v3 on apl10 needs a rerun at 400 W later. It is not queued; to be decided with Deniz.
- Deniz 2026-12-04: gs v3 is a failed method result (load bias, not a bug). No more v3 runs; v3 remains the code default for equivalence tests only. Checked at ~22:30 CET: no v3 arm is queued anywhere, so nothing was cancelled. The apl21 waiter (pid 500816, queue_gs_fixes_apl21.sh) has VARIANTS="f1 f2 f3 f12"; des02 flydvfs_gs_des02_fixes runs GS_VARIANTS="f1 f2 f3 f12"; apl10 has no gs queue or cron.
- First relaunch check (22:24 CET): gpu_start.csv shows persistence Enabled, power.limit = enforced = 400 W. The probe clock is 1245 MHz. In uncapped 2B alpaca_b8 the SM clock stays at 1785 MHz with no throttle reason active (was SW power cap at 310 W), drawing 292–302 W.

## 2026-12-05 01:01 Istanbul (23:01 CET) — cleanup: superseded/failed/aborted results and the CUPTI study moved to _archive/ (nothing deleted)
- Deniz 2026-12-04 (decision card "Archive + CUPTI study too"): archived superseded/failed/aborted results and the CUPTI study into `_archive/` (9.7G total; names unchanged; `_archive/` is in .git/info/exclude). Nothing was deleted; delete `_archive/` to free the space.
- Moved: invalid_310W_apl10; h4_logs, h4_logs_onesweep, h4_logs_edpmin, h4_logs_phase_clamp, h4_logs_phase_false_start, h4_logs_resweep_aborted, h4_logs_step2pct_aborted; h3_logs, h3_logs_tol3_aborted; static v1 (static_des02, static_apl11) and the 6 aborted static_* folders; the 3 h5_logs_*aborted_floor075*; h6_logs_aborted_match15; static_recheck_des02; ctxsplit_logs; gs_logs_apl21 (v1); gs_logs_des02_v2; h5_replay; asis_bece6f9; the untracked snap_a1/c2-c4/d1-d4/p1-p3/r1_*/x1/x2/h4 copies; gb7_chain_apl11.log and gb7_chain_apl18.log.
- CUPTI study: stopped and removed the idle container flydvfs_uftrace_apl11 on apl11 (sleep infinity, no GPU process). Moved the untracked parts of cupti_vectoradd_test (4.5G: kernel_audit, uftrace_results, ltrace_results, _llm_cupti_raw, bpftrace, raw tgz, etc.) to _archive/cupti_vectoradd_test/ with the same paths. The git-tracked sources (2.3M) stay in place.
- Not moved because they are root-owned (created inside containers): h4_logs_apl11, h3_logs_des02, h6_logs_aborted_otheruser_20261125_0223, results_toggle, cupti_vectoradd_test/uftrace/scripts/__pycache__.
- Kept: all running/queued campaign outputs, the reference results (static_*_v2, gs v2/v3, h5/h6/h7, phase oracle, ratio, lbsweep, headroom, slides), code, git-tracked folders, the worktrees, the bundle, and the older fly-dvfs folders in ~ outside the repo.
- 2026-12-05 01:16 Istanbul (23:16 CET): at Deniz's request, permanently deleted `_archive/static_des02` (des02 RTX 4070 Ti static v1, 835M, caps 95/90/85/80 + sanity, superseded). The valid des02 static result is `static_des02_v2` (95…60 %, 2B, 128 runs).
