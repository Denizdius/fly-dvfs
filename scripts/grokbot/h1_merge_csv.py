"""grokbot: merge a rerun tree into the main h1 tree in a compare_all CSV (rerun rows only for cases the main tree lacks).
usage: h1_merge_csv.py IN.csv OUT.csv MAIN_TREE RERUN_TREE"""
import csv, sys
inp, out, main, rerun = sys.argv[1:5]
rows = list(csv.DictReader(open(inp)))
have = {(r["arm"], r["case"]) for r in rows if r["tree"] == main}
n = 0
for r in rows:
    if r["tree"] == rerun and (r["arm"], r["case"]) not in have:
        r["tree"] = main; n += 1
w = csv.DictWriter(open(out, "w", newline=""), fieldnames=list(rows[0].keys())); w.writeheader(); w.writerows(rows)
print(f"merged {n} rows of {rerun} into {main}")
