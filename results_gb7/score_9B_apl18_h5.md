## apl18 Qwen3.5-9B: h5_logs/9B vs ratio_logs/9B; dE/dDur/dEDP %; cap % of max 3105 MHz (d/p)
| shape | dE / dDur / dEDP | cap | base E (J) / dur (s) | method |
|---|---|---|---|---|
| alpaca_b8 | -18.2/+6.4/-13.0 | 70.1 | 275366 / 703.9 | nvml/nvml |
| alpaca_b16 | -18.2/+6.6/-12.7 | 70.5 | 152489 / 366.7 | nvml/nvml |
| alpaca_b32 | -15.5/+3.7/-12.4 | 84.1 | 107441 / 225.2 | nvml/nvml |
| alpaca_b64 | -16.1/+3.6/-13.0 | 83.9 | 65811 / 128.5 | nvml/nvml |
| alpaca_b128 | -17.4/+3.5/-14.5 | 83.5 | 42780 / 79.6 | nvml/nvml |
| alpaca_b256 | -18.2/+4.1/-14.8 | 83.5 | 42676 / 80.5 | nvml/nvml |
| alpaca_b256_o2000 | -17.4/+5.8/-12.6 | 79.3 | 140236 / 274.7 | nvml/nvml |
| longbench_b8 | -20.8/+11.3/-11.8 | 70.1 | 498800 / 1084.0 | nvml/nvml |
| longbench_b16 | -18.9/+7.9/-12.5 | 70.0/p84.0 | 376774 / 747.0 | nvml/nvml |
| longbench_b32 | -18.2/+6.5/-12.9 | 81.6/p83.9 | 331367 / 603.7 | nvml/nvml |
| longbench_b64 | -17.5/+6.5/-12.1 | 84.1 | 353950 / 636.8 | nvml/nvml |
| longbench_b128 | -19.3/+5.9/-14.6 | 83.9 | 348889 / 614.0 | nvml/nvml |
| longbench_b256 | -18.3/+6.1/-13.3 | 84.3 | 350727 / 611.1 | nvml/nvml |
| longbench_b256_o2000 | -17.6/+5.5/-13.1 | 84.1 | 658626 / 1199.8 | nvml/nvml |
mean (n=14): -17.96/+5.96/-13.10
