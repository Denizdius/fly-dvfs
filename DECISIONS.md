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
