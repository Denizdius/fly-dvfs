"""grokbot h1: per-run controller summary (fb_summary.json). usage: h1_summary.py EXP"""
import json, glob, sys
for f in sorted(glob.glob(f"/data/fly-dvfs-grokbot/flydvfs-results/grokbot_{sys.argv[1]}/*/*/r*/fb_summary.json")):
    d = json.load(open(f)); arm, case, r = f.split("/")[-4:-1]
    lat = d.get("switch_latency", {}); h = d["hook"]
    print(f"{arm:7s} {case:24s} {r} start={d.get('control_start_after_launch_s')}s sust={d.get('sustained_mhz')} "
          f"switches={d['switches']} lat_down/up={lat.get('down_ms')}/{lat.get('up_ms')}ms hook_msgs={h['received']} gaps={h['seq_gaps']}")
    print(f"     time@level={d['level_time_s']}")
    for k, v in sorted(d["buckets"].items(), key=lambda kv: -kv[1]["windows"])[:4]:
        print(f"     {k:8s} win={v['windows']:4d} n={v['n']} jpt={v['jpt']}")
