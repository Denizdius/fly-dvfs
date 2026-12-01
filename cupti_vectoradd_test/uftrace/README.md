# uftrace vector-add CUPTI traces

In-process library-call traces of the NVIDIA CUPTI pm_sampling vector-add sample
and the native vector-add arm, as a lower-overhead replacement for ltrace.

Sources live in `src/` (self-contained; not a symlink to ltrace):

  vector_add_native.cu              native arm, no CUPTI (100000 iterations)
  vector_add_pm_sampling.cu         continuous PM sampling (100000 iterations)
  vector_add_pm_sampling_onoff.cu   5 s on / 5 s off
  vector_add_pm_common.h            shared PM helpers
  pm_sampling.h                     CUPTI helpers

Build with `bash uftrace/scripts/build.sh <bin-dir>`. The previous
`uftrace/oursettings/` snapshot was the pre-cleanup combined source; it was
removed because the live sources above replaced it.

- Existing image name kept: `grokbot_vadd_uftrace:13.2.1`.
  Current compile-check / in-container runs use the already-present `dvfs:latest`.
- Binaries are built with `-cudart shared`.
- NVML 100 ms logger writes a separate `nvml.csv` (not merged into the JSON).
- uftrace: `uftrace record --force --no-event` with regex filters
  `cupti.*`, `cuda.*`, `__cuda.*`, `cuLaunchKernel`, `cuMemcpy.*`, `cuCtxSynchronize`.
  Export: `uftrace dump --chrome` (uftrace 0.15; `--format=chrome` is invalid).
- bpftrace: uprobes/uretprobes on libcupti, libcudart, libcuda; converted to Chrome JSON.

Host runner: `bash uftrace/scripts/run_uftrace.sh apl11_a100`
or `... des03_rtx4070ti` / `des02_rtx4070ti`.
In-container: `bash uftrace/scripts/run_incontainer.sh CONTAINER TAG`.
The 100000-iteration count and 5 s on/off interval are compiled into the binaries.
bpftrace (after uftrace succeeds): `bash bpftrace/scripts/run_bpftrace.sh TAG RUNS`.
