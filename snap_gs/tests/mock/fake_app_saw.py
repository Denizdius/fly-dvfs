"""Fake vLLM for the gs trial-rule tests: decode only. The running count follows a sawtooth between RUN_HI and RUN_LO every SAW_S s
(as vLLM's batch does), so the min/max inside any 5 s window varies by > 15 %. At JUMP_AT s the whole sawtooth is scaled by JUMP_TO.
usage: fake_app_saw.py DURATION [JUMP_AT JUMP_TO]"""
import os, socket, struct, time, json, random, sys
FMT = struct.Struct("<dQIIIQII"); ST = os.environ.get("MOCK_GPU_STATE", "/tmp/mock_gpu_state.json")
dur = float(sys.argv[1]) if len(sys.argv) > 1 else 90
jump_at = float(sys.argv[2]) if len(sys.argv) > 2 else 1e9
jump_to = float(sys.argv[3]) if len(sys.argv) > 3 else 1.0
HI, LO, SAW_S = 64, 44, 3.0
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
    nr = int(round((HI - (HI - LO) * ((el % SAW_S) / SAW_S)) * (jump_to if el >= jump_at else 1.0)))
    st = 0.02 * (nr / 64) * (1 + 0.6 * (2865 / f - 1)) * (1 + rng.gauss(0, 0.02))
    seq += 1
    s.sendto(FMT.pack(time.monotonic(), seq, nr, nr, nr, nr * 600, 0, nr), path)
    time.sleep(st)
setbusy(False)
