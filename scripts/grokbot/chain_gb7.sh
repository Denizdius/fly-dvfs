#!/bin/bash
# GB-7 overnight chain (run on the host: setsid nohup bash chain_gb7.sh SERVER &).
#  apl18: wait clean -> h6 2B (launch_h6.sh) -> score vs old h5 (score_h6_vs_h5.py --pick) -> wait clean -> 9B with winner (launch_9b.sh)
#  apl11: wait for grokbot_h5_9b to exit -> wait clean -> uncapped 9B baseline (campaign_9b_base.sh; no A100 9B baseline exists)
# "clean" = w shows only <user> + tensorhive, no running container, no GPU compute process; 2 checks 60 s apart.
set -u
S="$1"; R=$HOME/fly-dvfs-grokbot; L=$R/gb7_chain_$S.log; cd "$R"
log(){ echo "$(date '+%F %T %Z') $*" | tee -a "$L"; }
dec(){ printf '\n## %s: %s\n\n%s\n' "$(date '+%Y-%m-%d %H:%M CET')" "$1" "$2" >> "$R/DECISIONS.md"; }
others(){ w -h | awk '{print $1}' | sort -u | grep -v -E '^(<user>|tensorhi)' | tr '\n' ' '; }
idle(){ [ -z "$(docker ps -q)" ] && [ -z "$(nvidia-smi --query-compute-apps=pid --format=csv,noheader)" ]; }
wait_clean(){ local n=0; while true; do
  if [ -z "$(others)" ] && idle; then sleep 60; if [ -z "$(others)" ] && idle; then log "clean: users=$(w -h | awk '{print $1}' | sort -u | tr '\n' ' ')"; return; fi; fi
  [ $((n % 15)) -eq 0 ] && log "waiting: others='$(others)' containers='$(docker ps --format '{{.Names}}' | tr '\n' ' ')'"; n=$((n+1)); sleep 120; done; }
log "chain start $S pid $$"
if [ "$S" = apl18 ]; then
  if [ ! -s "$R/h6_logs/campaign_status.txt" ] || ! grep -q 'campaign apl18 full end' "$R/h6_logs/campaign_status.txt"; then
    wait_clean; bash scripts/grokbot/launch_h6.sh apl18 2>&1 | tee -a "$L"
    dec "GB-7 chain: h6 2B launched on apl18 (5090)" "- $(docker ps --filter name=grokbot_h6 --format '{{.ID}} {{.Names}}') started $(date '+%H:%M CET') by chain_gb7.sh after w showed only <user> + tensorhive and the GPU was idle (2 checks 60 s apart)."
    rc=$(docker wait grokbot_h6); log "grokbot_h6 exited $rc"
  fi
  python3 scripts/grokbot/score_h6_vs_h5.py apl18 > "$R/h6_logs/score_2B_apl18.md" 2>&1
  pick=$(python3 scripts/grokbot/score_h6_vs_h5.py apl18 --pick 2>/dev/null || echo h5)
  log "pick=$pick; $(tail -1 "$R/h6_logs/score_2B_apl18.md")"
  dec "GB-7 chain: 5090 h6 2B finished; 9B uses $pick" "- Scores (score_h6_vs_h5.py, vs compare_20261111, generation window):
\`\`\`
$(tail -5 "$R/h6_logs/score_2B_apl18.md")
\`\`\`
- Rule (t230u/t231u): h6 for 9B only if it completed all 14 shapes and has the lower mean dEDP than old h5; otherwise old h5. Picked: $pick."
  wait_clean; bash scripts/grokbot/launch_9b.sh apl18 "$pick" 2>&1 | tee -a "$L"
  dec "GB-7 chain: 5090 9B launched with $pick" "- $(docker ps --filter name=grokbot_${pick}_9b --format '{{.ID}} {{.Names}}') at $(date '+%H:%M CET'). Logs ${pick}_logs/9B/. Context not shortened."
  rc=$(docker wait grokbot_${pick}_9b); log "grokbot_${pick}_9b exited $rc"
  dec "GB-7 chain: 5090 9B ($pick) finished" "- exit $rc at $(date '+%H:%M CET'); status: $(grep -c 'END' $R/${pick}_logs/9B/campaign_status.txt) runs, $(grep -c 'exit=[1-9]' $R/${pick}_logs/9B/campaign_status.txt) failed."
elif [ "$S" = apl11 ]; then
  docker ps -q --filter name=grokbot_h5_9b | grep -q . && { rc=$(docker wait grokbot_h5_9b); log "grokbot_h5_9b exited $rc"; }
  dec "GB-7 chain: A100 h5 9B finished" "- exit ${rc:-?} at $(date '+%H:%M CET'); $(grep -c 'END' $R/h5_logs_apl11/9B/campaign_status.txt) runs, $(grep -c 'exit=[1-9]' $R/h5_logs_apl11/9B/campaign_status.txt) failed. Next: uncapped 9B baseline (none stored for the A100), same commands without the hook, NVML sampler for nvml.csv."
  wait_clean
  docker rm -f grokbot_base_9b >/dev/null 2>&1
  docker run -d --name grokbot_base_9b --gpus all --privileged --ipc=host -e HOST_UID=$(id -u):$(id -g) -v my_volume:/data -v $R:/code dvfs:latest \
    bash -lc "bash /code/scripts/grokbot/campaign_9b_base.sh apl11 base; nvidia-smi -rgc; nvidia-smi -rmc" 2>&1 | tee -a "$L"
  dec "GB-7 chain: A100 uncapped 9B baseline launched" "- grokbot_base_9b $(docker ps -q --filter name=grokbot_base_9b) at $(date '+%H:%M CET'); logs base_logs_apl11/9B/."
  rc=$(docker wait grokbot_base_9b); log "grokbot_base_9b exited $rc"
  dec "GB-7 chain: A100 9B baseline finished" "- exit $rc at $(date '+%H:%M CET'); $(grep -c 'END' $R/base_logs_apl11/9B/campaign_status.txt) runs, $(grep -c 'exit=[1-9]' $R/base_logs_apl11/9B/campaign_status.txt) failed."
fi
log "chain end $S"
