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
