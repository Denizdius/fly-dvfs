#!/usr/bin/env bash
# Offline checks for flydvfs_gs (no GPU): unit tests vs the GPOEO transcription, static-curve simulation, mock replay.
set -e
cd "$(dirname "$0")/.."
python3 tests/test_golden.py
python3 tests/sim_static.py 20 0.03 | tail -8   # needs the static curves (see SIM_DIR in sim_static.py)
rm -f /tmp/gs_mock_state.json
PYTHONPATH=$PWD:$PWD/tests/mock MOCK_GPU_STATE=/tmp/gs_mock_state.json \
  python3 -m flydvfs_gs --out /tmp/gs_mock_smoke --max-mhz 3150 -- python3 tests/mock/fake_app_h7.py 120
python3 -c "import json; d=json.load(open('/tmp/gs_mock_smoke/gs_summary.json')); print({k: (v['state'], v['held_pct'], v['n_trials']) for k, v in d['phases'].items()})"
