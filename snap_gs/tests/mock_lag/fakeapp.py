# fake vLLM: 5 s load, then waves: prefill 4 s (step 0.2 s, compute-bound t~1/f), decode 40 s (step 0.03 s, t = 0.02+0.01/f)
import os, socket, struct, time, json, sys, random
dur = float(sys.argv[1]) if len(sys.argv) > 1 else 90
time.sleep(5)
s = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM); FMT = struct.Struct("<dQIIIQII"); sock = os.environ["FLYDVFS_HOOK_SOCK"]
def f():
    try:
        d = json.load(open("/tmp/fake_gpu.json")); tgt = d["lock"] or 2000; dt = time.monotonic() - d["t"]
        c = tgt if dt >= 0.4 else d["frm"] + (tgt - d["frm"]) * dt / 0.4
        return c / 2000
    except Exception: return 1.0
seq = 0; t0 = time.monotonic(); ctx = 1000
while time.monotonic() - t0 < dur:
    ph = (time.monotonic() - t0) % 44
    seq += 1
    if ph < 4:
        s.sendto(FMT.pack(time.monotonic(), seq, 8192, 0, 4, ctx, 10, 4), sock); time.sleep(0.2 / f() * random.uniform(0.97, 1.03))
    else:
        ctx += 64
        s.sendto(FMT.pack(time.monotonic(), seq, 64, 64, 64, ctx, 0, 64), sock); time.sleep((0.02 + 0.01 / f()) * random.uniform(0.95, 1.05))
