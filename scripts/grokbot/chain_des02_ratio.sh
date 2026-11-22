#!/bin/bash
# grokbot des02 chain: wait for idle GPU (no compute apps, no grokbot_* container; 2 checks 60 s apart),
# run p12 (baseline + static) in container grokbot_r4070, then wait until snap_h3 is committed in the fork, run h3 (grokbot_h3_4070).
cd ~/fly-dvfs-grokbot
free() { ! docker ps --format '{{.Names}}' | grep -q '^grokbot_' && [ -z "$(nvidia-smi --query-compute-apps=pid --format=csv,noheader)" ]; }
waitfree() { while true; do if free; then sleep 60; free && return; fi; echo "busy $(date -Is)"; sleep 60; done; }
run() { docker rm -f "$1" >/dev/null 2>&1; docker run -d --name "$1" --gpus all --privileged --ipc=host -v my_volume:/data -v $HOME/fly-dvfs-grokbot:/code dvfs \
          bash -lc "bash /code/scripts/grokbot/campaign_des02_ratio.sh $2"; docker wait "$1"; }
echo "chain start $(date -Is)"
waitfree; echo "launch p12 $(date -Is)"; run grokbot_r4070 p12; echo "p12 done $(date -Is)"
until [ -n "$(git log --oneline -1 -- snap_h3)" ]; do echo "waiting for snap_h3 commit $(date -Is)"; sleep 900; done
echo "snap_h3 commit: $(git log --oneline -1 -- snap_h3)"
waitfree; echo "launch h3 $(date -Is)"; run grokbot_h3_4070 h3; echo "h3 done $(date -Is)"
nvidia-smi -pl 285 >/dev/null 2>&1; echo "chain end $(date -Is)"
