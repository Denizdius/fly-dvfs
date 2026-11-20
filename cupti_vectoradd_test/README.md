# cupti_vectoradd_test: native vector add vs CUPTI PM sampling sample

Two arms, the same kernel, vector size, launch config and 100000-launch loop. One rep per arm per GPU.
- **native**: `src/vector_add_native.cu`. No CUPTI.
- **cupti_pm**: `src/vector_add_pm_sampling.cu`. This is NVIDIA's CUPTI `pm_sampling` sample with `NUM_OF_ITERATIONS` 100 -> 100000. Default metrics and sampling interval are kept as shipped.

## Sample source
- `nvcr.io/nvidia/cuda:13.2.1-devel-ubuntu24.04`, path `/usr/local/cuda/extras/CUPTI/samples/pm_sampling` (CUPTI 13.2.1).
  An unmodified copy (plus `samples/common`) is in `src/nvidia_cupti_13.2.1_samples/`.
  md5: pm_sampling.cu 9585a698db3a6fbdba34a3f13e22c2dc, pm_sampling.h 4abedf6d4508506e75749181bce7b7ef, Makefile 37d64fc3ec93035917dcb21d5d25f6de.
- Defaults used as shipped:
  - metrics `gr__cycles_active.avg`, `gr__cycles_elapsed.max`, `gpu__time_duration.sum`, `sm__inst_executed_realtime.avg.per_cycle_active`, `sm__cycles_active.avg`
  - `samplingInterval` 10000, trigger mode `CUPTI_PM_SAMPLING_TRIGGER_MODE_GPU_SYSCLK_INTERVAL`
  - hardware buffer 512 MB, maxSamples 10000
  - decode thread running during the workload
- Workload, unchanged from the sample: `vectorAdd` on int, N = 4096*4096*2 (32M elements, 128 MB per vector), 512 threads/block.
- Changes in the cupti_pm source (all marked `grokbot`):
  - the iteration count
  - CLOCK_MONOTONIC `MARK` lines
  - cudaEvent timing around the loop (`LOOP_GPU_MS`, `PER_LAUNCH_US`)
  The native source uses identical timing code.

## Environment (both arms, both hosts)
| | |
|---|---|
| image | `nvcr.io/nvidia/cuda:13.2.1-devel-ubuntu24.04` |
| digest | `nvcr.io/nvidia/cuda@sha256:44a9504c6dfb50b1241464241b02a93871928f373de6f5a644cf5fe9f080aa63`. The image Id is the same on apl18 and des02, and runs pull by digest. |
| CUDA toolkit | 13.2.1 (nvcc `cuda_13.2.r13.2/compiler.37668154_0`) |
| CUPTI | `CUPTI_API_VERSION` 130201, `libcupti.so.2026.1.1` |
| driver | apl18 595.71.05, des02 595.99.02 (driver CUDA 13.2) |
| GPUs | apl18 RTX 5090 (power limit 600 W), des02 RTX 4070 Ti (285 W enforced, 366 W max) |

- Containers: `grokbot_vadd_build_<host>`, `grokbot_vadd_<arm>_<host>`, `grokbot_vadd_chown_<host>`.
  All run with `--gpus all --cap-add=SYS_ADMIN --ipc=host`; the flags are identical for both arms. The hosts have RmProfilingAdminOnly=1.
- Build: `scripts/build.sh`, using the sample Makefile flags (SMS 75..121 gencode, -lineinfo). The native arm is built without -lcupti.
- No clocks or power limits were changed. `nvsmi_before/after.csv` show default limits.
- apl11 was **not** used (another user, <other-user>, was on it). No apl11 folders exist.

## Method
- `scripts/run_test.sh HOST_TAG`:
  1. Pre-check: nvidia-smi compute apps and docker ps.
  2. Build.
  3. native, then a 30 s cool-down, then cupti_pm.
- Per arm: the NVML logger (`scripts/nvml_logger.c`, 20 ms, CLOCK_MONOTONIC) runs 10 s idle, then the workload, then 10 s idle.
  It logs power (`nvmlDeviceGetPowerUsage` and the instant field), SM/mem clock, mem used, util, temperature and pstate.
- Summary (`scripts/summarize.py`):
  - Window: MARK workload_start..workload_end (first launch to after cudaDeviceSynchronize).
  - Avg power and energy: trapezoid of NVML instant power over the window.
  - `energy_counter_j` (nvmlDeviceGetTotalEnergyConsumption) is listed but **not valid** on these GeForce cards; it reports about 38 W at idle on the 5090.
- Figures: `scripts/plot_power.py`, power over time, t = 0 at workload start.

## Results (one rep)
Neither run is under 10 s: 5090 about 25.5 s, 4070 Ti about 88.8 s.

| GPU | arm | duration (s) | avg power (W) | energy (J) | avg SM (MHz) | avg mem (MHz) | max mem used (MiB) | kernel/launch (us) |
|---|---|---|---|---|---|---|---|---|
| RTX 5090 (apl18) | native | 25.539 | 340.01 | 8683.3 | 2894.0 | 13759.0 | 1387.3 | 255.385 |
| RTX 5090 (apl18) | cupti_pm | 25.545 | 421.55 | 10768.7 | 2881.3 | 13804.9 | 1387.3 | 255.453 |
| RTX 5090 (apl18) | **delta** | +0.006 (+0.02%) | +81.54 (+23.98%) | +2085.4 (+24.02%) | -12.7 (-0.44%) | +45.9 (+0.33%) | +0 (+0.00%) | +0.068 (+0.03%) |
| RTX 4070 Ti (des02) | native | 88.765 | 132.62 | 11772.0 | 2886.9 | 10217.7 | 1109.9 | 887.646 |
| RTX 4070 Ti (des02) | cupti_pm | 88.748 | 154.53 | 13714.1 | 2880.9 | 10252.0 | 1109.9 | 887.48 |
| RTX 4070 Ti (des02) | **delta** | -0.017 (-0.02%) | +21.91 (+16.52%) | +1942.1 (+16.50%) | -6 (-0.21%) | +34.3 (+0.34%) | +0 (+0.00%) | -0.166 (-0.02%) |

PM samples collected: 5090 1,024,669; 4070 Ti 10,883,485. Result verification passed in all four runs.
Kernel time is unchanged (within 0.03%). The cost of PM sampling shows up as GPU power: +82 W (+24%) on the 5090 and +22 W (+16.5%) on the 4070 Ti, at the same SM clock and duration, so energy rises by the same percentage.

Files:
- `results/<arm>/<host>/`: `nvml.csv`, `run.log`, `summary.csv`
- `results/summary_all.csv`: includes the delta rows
- `figures/power_<host>.png|pdf`
