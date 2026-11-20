# cupti_experiments_qwen3_2b (export 19 Nov 2026)

Model in all runs: **Qwen3.5-2B** (run metadata `/data/fly-dvfs/TokenPowerBench/Qwen3.5-2B`; folder name kept as requested).
GPUs: RTX 5090 (apl18), RTX 4070 Ti (des02), A100 80GB PCIe (apl11).

## cupti_test/ — CUPTI overhead campaign, 18 Nov 2026 (code bece6f9 + cupti-only flag, 1024 prompts, 500 output tokens, one rep)
Arm folders: baseline/, cupti_on/ (CUPTI attached, PM sampling off = `cupti-idle`), cupti_pm_250ms/, cupti_pm_500ms/, cupti_pm_1000ms/, cupti_pm_2000ms/.
Each holds `<arm>.csv` (3 GPU blocks separated by a blank line; GPU header row per block) and `figures/` (per GPU x shape: baseline vs that arm, PDF + PNG).
`all_arms_figures/` = baseline vs all arms overlaid (used in tex). `tex/` = cupti_test_tables.tex/.pdf and cupti_test_figures.tex/.pdf.
Energy = NVML power integrated at 100 ms by TokenPowerBench (primary). The NVML energy counter was not logged in these runs (column `energy_counter_J` = n/a).
Shapes: alpaca and longbench x batch 64/128/256. All 36 cases x 3 GPUs present, all exit 0.
Source roots: apl18 ~/flydvfs_5090_investigation/cupti_overhead/runs/20261118_132316, ~/flydvfs_a100_investigation/cupti_overhead/runs/20261118_132258, ~/rtx4070ti_cupti_overhead/runs/20261118_132654.

## on_off_test/ — PM sampling 5 s on / 5 s off, 19 Nov 2026 (default clocks)
`baseline.csv` (PM-off windows of the same run + the 18 Nov no-CUPTI alpaca b64 whole-run baseline) and `on_off_test.csv` (PM-on windows + whole toggle run),
same columns as cupti_test where measurable (per-token metrics are n/a per 5 s window). `figures/` overview and load zoom per GPU (PDF + PNG), redrawn 20 Nov 2026, generation window only:
t = 0 at generation start (TokenPowerBench start_time; model load, CUDA-graph capture, warm-up and idle excluded), x runs to end_time (5090 79.0 s, 4070 Ti 243.9 s, A100 100.0 s). One NVML power line (20 ms poll); light shading = PM sampling on (sampler's own cuptiPmSamplingStart..Stop, ~4.9 s), unshaded = PM off (~5.1 s). Load zoom = four on/off cycles mid-generation. Idle-zoom figures were dropped.
Y-axis 0 to the card's max power limit: 5090 600 W, 4070 Ti 366 W, A100 300 W.
`tex/on_off_test.tex/.pdf` includes the main tables, per-segment steps with 95% CI, controls, figures and per-cycle appendix.
Source: apl18 ~/fly-dvfs-grokbot/results_toggle/{apl18_20261119_020240, des02_20261119_020250, apl11_20261119_020307}.
