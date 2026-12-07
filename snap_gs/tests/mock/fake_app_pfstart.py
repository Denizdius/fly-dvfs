"""Fake vLLM with a prefill-heavy start (audit 2026-12-07): a 1-request warm-up (20 decode steps), then 6 s of prefill steps
during which the mock GPU runs at 1800 MHz (power-limited prefill), then decode at the natural 2865 MHz. Runs DURATION s."""
import os, socket, struct, time, json, sys
FMT = struct.Struct("<dQIIIQII"); ST = os.environ.get("MOCK_GPU_STATE", "/tmp/mock_gpu_state.json")
dur = float(sys.argv[1]) if len(sys.argv) > 1 else 30
s = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM); path = os.environ["FLYDVFS_HOOK_SOCK"]
def put(**kw):
    d = {}
    try: d = json.load(open(ST))
    except Exception: pass
    d.update(kw); json.dump(d, open(ST, "w"))
time.sleep(1.0); put(busy=True, pf=False)
seq = 0
def step(tot, dec, nr):
    global seq
    seq += 1; s.sendto(FMT.pack(time.monotonic(), seq, tot, dec, nr, nr * 600, 0, nr), path)
for _ in range(20):                      # warm-up: 1 request
    step(1, 1, 1); time.sleep(0.01)
put(pf=True); t0 = time.monotonic()
while time.monotonic() - t0 < 6.0:       # prefill-heavy start
    step(8192, 8, 64); time.sleep(0.05)
put(pf=False)
while time.monotonic() - t0 < dur:
    step(64, 64, 64); time.sleep(0.02)
put(busy=False)
