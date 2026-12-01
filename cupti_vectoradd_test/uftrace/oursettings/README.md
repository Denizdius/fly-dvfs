The live PM sampling sources now live in ../src/:

  vector_add_pm_sampling.cu         continuous sampling (100000 iterations)
  vector_add_pm_sampling_onoff.cu   5 s on / 5 s off
  vector_add_pm_common.h            shared helpers
  pm_sampling.h                     CUPTI helpers

The files in this directory are the historical pre-cleanup snapshot
and are no longer built. Use ../scripts/build.sh.
