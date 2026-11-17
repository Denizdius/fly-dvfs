#!/bin/bash
# chain_des02.sh PREV NEXT CONFIGS CASES : on des02, wait for container PREV, snapshot code, start NEXT (image dvfs)
PREV=$1; NEXT=$2; CONF=$3; CASES=$4
until docker inspect "$PREV" >/dev/null 2>&1; do sleep 60; done
docker wait "$PREV"
cd ~/fly-dvfs-grokbot
if [ ! -d "snap_$NEXT" ]; then mkdir -p "snap_$NEXT" && git archive HEAD flydvfs | tar -x -C "snap_$NEXT" && chmod -R a+rwX "snap_$NEXT" && echo "snap_$NEXT = $(git rev-parse --short HEAD)" > "snap_$NEXT/COMMIT"; fi
docker run -d --name "grokbot_$NEXT" --gpus all --privileged --ipc=host -v my_volume:/data -v $HOME/fly-dvfs-grokbot:/code dvfs bash -lc "bash /code/scripts/grokbot/campaign_des02b.sh $NEXT /code/scripts/grokbot/$CONF /code/scripts/grokbot/$CASES"
