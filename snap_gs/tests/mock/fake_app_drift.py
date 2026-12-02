"""Fake vLLM for the drift test: like fake_app_h7.py (decode only, no prefill), but at DRIFT_AT s the batch drops
from 64 to 24 running requests (fewer tokens per step, shorter steps), which changes tokens/s, power and running count."""
import os, socket, struct, time, json, random, sys
FMT = struct.Struct("<dQIIIQII"); ST = os.environ.get("MOCK_GPU_STATE", "/tmp/mock_gpu_state.json")
dur = float(sys.argv[1]) if len(sys.argv) > 1 else 200
drift_at = float(sys.argv[2]) if len(sys.argv) > 2 else 120
s = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM); path = os.environ["FLYDVFS_HOOK_SOCK"]
def setbusy(b):
    d = {}
    try: d = json.load(open(ST))
    except Exception: pass
    d["busy"] = b; json.dump(d, open(ST, "w"))
time.sleep(1.0); setbusy(True)
t0 = time.monotonic(); seq = 0; rng = random.Random(1)
while time.monotonic() - t0 < dur:
    try: lock = json.load(open(ST)).get("lock")
    except Exception: lock = None
    f = min(2865, lock) if lock else 2865
    el = time.monotonic() - t0
    nr = 64 if el < drift_at else 24
    st = (0.02 if nr == 64 else 0.012) * (1 + 0.6 * (2865 / f - 1)) * (1 + rng.gauss(0, 0.02))
    seq += 1
    s.sendto(FMT.pack(time.monotonic(), seq, nr, nr, nr, nr * 600, 0, nr), path)
    time.sleep(st)
setbusy(False)
