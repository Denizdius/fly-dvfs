"""Fake vLLM for the power-drift tests (Deniz t438u/t440u: drift monitor on power only). Decode only, constant batch of 64 running
requests; the running count follows a small sawtooth so the period detection has something to find. At each time in TIMES the mock
GPU's power is multiplied by the matching FACTOR (mock pynvml reads "power_scale" from the shared state file).
usage: fake_app_power.py DURATION [TIME FACTOR]..."""
import os, socket, struct, time, json, random, sys
FMT = struct.Struct("<dQIIIQII"); ST = os.environ.get("MOCK_GPU_STATE", "/tmp/mock_gpu_state.json")
dur = float(sys.argv[1]); ev = [(float(sys.argv[i]), float(sys.argv[i + 1])) for i in range(2, len(sys.argv) - 1, 2)]
s = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM); path = os.environ["FLYDVFS_HOOK_SOCK"]
def setstate(**kw):
    d = {}
    try: d = json.load(open(ST))
    except Exception: pass
    d.update(kw); json.dump(d, open(ST, "w"))
time.sleep(1.0); setstate(busy=True, power_scale=1.0)
t0 = time.monotonic(); seq = 0; rng = random.Random(1); scale = 1.0
while time.monotonic() - t0 < dur:
    try: lock = json.load(open(ST)).get("lock")
    except Exception: lock = None
    f = min(2865, lock) if lock else 2865
    el = time.monotonic() - t0
    want = 1.0
    for te, fe in ev:
        if el >= te: want = fe
    if want != scale:
        scale = want; setstate(power_scale=scale)
    nr = int(round(64 - 6 * ((el % 3.0) / 3.0)))
    st = 0.02 * (nr / 64) * (1 + 0.6 * (2865 / f - 1)) * (1 + rng.gauss(0, 0.02))
    seq += 1
    s.sendto(FMT.pack(time.monotonic(), seq, nr, nr, nr, nr * 600, 0, nr), path)
    time.sleep(st)
setstate(busy=False)
