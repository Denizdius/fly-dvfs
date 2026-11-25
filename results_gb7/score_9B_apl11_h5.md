## apl11 Qwen3.5-9B: h5_logs_apl11/9B vs base_logs_apl11/9B; dE/dDur/dEDP %; cap % of max 1410 MHz (d/p)
| shape | dE / dDur / dEDP | cap | base E (J) / dur (s) | method |
|---|---|---|---|---|
| alpaca_b8 | -22.7/+9.7/-15.2 | 64.3 | 239062 / 807.7 | nvml/nvml |
| alpaca_b16 | -22.1/+8.2/-15.7 | 63.6 | 126227 / 425.6 | nvml/nvml |
| alpaca_b32 | -10.7/+1.5/-9.4 | 85.6 | 69736 / 235.5 | nvml/nvml |
| alpaca_b64 | -16.7/+3.9/-13.4 | 66.3 | 40227 / 136.1 | nvml/nvml |
| alpaca_b128 | -11.8/+3.6/-8.7 | 69.3 | 26521 / 89.8 | nvml/nvml |
| alpaca_b256 | -10.6/+7.2/-4.2 | 74.1 | 22392 / 75.8 | nvml/nvml |
| alpaca_b256_o2000 | -14.2/+8.0/-7.3 | 65.4 | 63373 / 212.9 | nvml/nvml |
| longbench_b8 | -20.5/+8.8/-13.4 | 66.4 | 358120 / 1204.2 | nvml/nvml |
| longbench_b16 | -17.0/+8.4/-10.0 | 60.2/p74.7 | 246824 / 829.4 | nvml/nvml |
| longbench_b32 | -15.0/+7.1/-9.0 | 63.9/p74.2 | 191007 / 641.0 | nvml/nvml |
| longbench_b64 | -12.5/+6.5/-6.8 | 74.7/p74.7 | 163430 / 548.7 | nvml/nvml |
| longbench_b128 | -10.9/+8.9/-2.9 | 68.0/p70.0 | 151708 / 508.1 | nvml/nvml |
| longbench_b256 | -9.4/+8.5/-1.7 | 68.5/p78.8 | 153056 / 512.3 | nvml/nvml |
| longbench_b256_o2000 | -10.4/+9.5/-1.9 | 68.5/p74.7 | 231225 / 773.8 | nvml/nvml |
mean (n=14): -14.60/+7.13/-8.54
