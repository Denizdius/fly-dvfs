"""Fake vLLM: first 3 s prefill, then prefill 1.5 s of every 10 s. argv: duration, uncapped prefill clock (decode: 2865).
Step time ~ 1 / clock, so with the mock's power (40 + 150 (f / 2865)^3 W) the best EDP is at 2323 MHz (74 % of 3150)."""
import json, os, socket, struct, sys, time
FMT = struct.Struct("<dQIIIQII"); ST = os.environ["MOCK_GPU_STATE"]; dur, npf = float(sys.argv[1]), int(sys.argv[2])
s = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM); path = os.environ["FLYDVFS_HOOK_SOCK"]


def nat(v):
    open(ST + ".tmpn", "w").write(str(v)); os.replace(ST + ".tmpn", ST + ".nat")


nat(npf); time.sleep(1.0)
try: d = json.load(open(ST))
except Exception: d = {}
d["busy"] = True; json.dump(d, open(ST, "w")); t0 = time.monotonic(); seq = 0; last = None
while (el := time.monotonic() - t0) < dur:
    pf = el < 3 or (el % 10) < 1.5; n = npf if pf else 2865
    if pf != last: nat(n); last = pf
    try: lock = json.load(open(ST)).get("lock")
    except Exception: lock = None
    f = min(n, lock) if lock else n; seq += 1
    s.sendto(FMT.pack(time.monotonic(), seq, *((2048, 32) if pf else (64, 64)), 64, 64 * 600, 0, 64), path)
    time.sleep(0.02 * 2865 / f)
