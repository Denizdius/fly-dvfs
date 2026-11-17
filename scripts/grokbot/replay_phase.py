"""Offline replay of the p3 phase detector on a recorded phase.txt. usage: replay_phase.py phase.txt [enter exit dwell hist]"""
import sys, collections, statistics as st
f = sys.argv[1]; ent = float(sys.argv[2]) if len(sys.argv) > 2 else 2.0; ex = float(sys.argv[3]) if len(sys.argv) > 3 else 1.4
dwell = float(sys.argv[4]) if len(sys.argv) > 4 else 0.3; hs = float(sys.argv[5]) if len(sys.argv) > 5 else 60
hist = collections.deque(); prev = None; phase = "decode"; last = -1e9; t0 = None; d = {"prefill": [], "decode": []}; sw = 0; tl = None
for line in open(f):
    p = line.split()
    if len(p) != 4: continue
    t, c = float(p[0]), int(p[2])
    if prev is None or t <= prev[0]: prev = (t, c); continue
    r = (c - prev[1]) / (t - prev[0]); prev = (t, c); tl = t
    hist.append((t, r))
    while hist and hist[0][0] < t - hs: hist.popleft()
    if t0 is None: t0 = t
    busy = sorted(x for _, x in hist if x > 0)
    if len(busy) < 20: continue
    ref = busy[len(busy) // 2]
    want = "prefill" if (phase == "decode" and r > ent * ref) else ("decode" if (phase == "prefill" and r < ex * ref) else phase)
    if want != phase and t - last >= dwell:
        d[phase].append(t - t0); t0 = t; phase = want; last = t; sw += 1
d[phase].append(tl - t0)
for k, v in d.items(): print(k, "n", len(v), "total_s %.2f" % sum(v), "median_s %.3f" % (st.median(v) if v else 0), "max %.2f" % (max(v) if v else 0))
print("switches", sw, "prefill_frac %.3f" % (sum(d["prefill"]) / max(1e-9, sum(d["prefill"]) + sum(d["decode"]))))
