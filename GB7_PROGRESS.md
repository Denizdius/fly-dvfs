# GB-7 progress
- 03:43 CET chains launched (setsid): apl18 /tmp/chain_gb7_run_apl18.sh (pid 2336653, waiting for <other-user> to log out -> h6 2B -> score -> 9B winner); apl11 /tmp/chain_gb7_run_apl11.sh (pid 2912113, waits grokbot_h5_9b -> uncapped 9B baseline grokbot_base_9b). Logs gb7_chain_<host>.log. Commit f3f3bdb.
- A100 2B: h5 -12.28 vs h6 -12.20 mean dEDP -> 9B uses h5 (grokbot_h5_9b 7c0151639885, started 03:35).
- To resume: check gb7_chain_*.log, docker ps, DECISIONS.md tail. Do NOT edit campaign_9b.sh while a 9B campaign runs.
