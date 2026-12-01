"""Deterministic unit tests for flydvfs_h7.search (run: python3 sim/test_search.py)."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "snap_h7"))
from flydvfs_h7.search import Search

def drive(s, edp, max_pairs=400, noise=None):
    k = 0
    while s.state == "search" and k < max_pairs:
        c = s.next_cand()
        if c is None:
            if s.state != "search":
                break
            continue
        g = 1 - edp(c) / edp(s.hold)
        if noise:
            g += noise[k % len(noise)]
        s.add(g); k += 1
    return k

def check(name, cond):
    print(("PASS " if cond else "FAIL ") + name)
    if not cond:
        global bad; bad += 1

bad = 0
# 1) convex curve with minimum at 0.75: 5% descent then 2.5% steps; settles at 0.75
f = lambda x: 1 + 4 * (x - 0.75) ** 2
s = Search(start=0.90); n = drive(s, f, noise=[0.001, -0.001])
check(f"min at 0.75 -> {s.hold} after {n} pairs", s.hold == 0.75 and s.state == "settled")
# 2) minimum below the floor: stops at floor 0.50
s = Search(start=0.90); drive(s, lambda x: x, noise=[0.001, -0.001])
check(f"monotone curve -> floor 0.50 ({s.hold})", s.hold == 0.50)
# 3) start below the optimum: down rejected, up confirmed (+0.74%) to 0.725; 0.75 only +0.25% (< 0.5%) -> stays 0.725
s = Search(start=0.70); drive(s, f, noise=[0.001, -0.001])
check(f"start 0.70 below min walks up to 0.725 ({s.hold})", s.hold == 0.725)
# 4) after a load change (recheck) with a new curve (min now 0.85) the search walks up to it
s = Search(start=0.90); drive(s, f, noise=[0.001, -0.001]); g = lambda x: 1 + 4 * (x - 0.85) ** 2
s.recheck(); drive(s, g, noise=[0.001, -0.001])
check(f"recheck: min moved 0.75 -> 0.85, hold follows ({s.hold})", abs(s.hold - 0.85) <= 0.026)
# 5) gains below 0.5% never move (flat curve)
s = Search(start=0.90); drive(s, lambda x: 1 + 0.002 * (x - 0.5), noise=[0.0005, -0.0005])
check(f"flat curve (0.1% per 5%) never moves ({s.hold})", s.hold == 0.90)
# 6) pure noise (zero true gain, +-4%): stops after max_pairs, does not walk to the floor
s = Search(start=0.90); drive(s, lambda x: 1.0, noise=[0.04, -0.04, 0.03, -0.03, 0.02, -0.02])
check(f"zero true gain, 4% noise -> stays at 0.90 ({s.hold}, moves {s.moves})", s.hold == 0.90)
# 7) same-MHz neighbors are skipped
s = Search(start=0.90, same=lambda a, b: round(a * 100) // 10 == round(b * 100) // 10)
c = s.next_cand(); check(f"neighbor snapping to the same MHz skipped -> cand {c}", c == 0.85 or c == 0.80)
# 8) never proposes a level above ceil or at 1.0
s = Search(start=0.975); s.recheck(); s.mode = "up"; s.cand = None
check("no candidate above 0.975", s.next_cand() is None)
print("FAILED" if bad else "ALL PASS", bad)
sys.exit(1 if bad else 0)
