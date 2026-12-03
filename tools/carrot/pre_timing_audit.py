"""Offline PRE timing audit. Never imports control code or publishes commands.

Run in a checkout matching the recorded schema:
  python tools/carrot/pre_timing_audit.py recording.zip
Or replay a CSV with the exported field names:
  python tools/carrot/pre_timing_audit.py nav.csv
"""
import argparse
import collections
import csv
import json
import subprocess
import zipfile
from pathlib import Path

FIELDS = ("seg time session pre_valid target deadline current_present current_dist "
          "current_type current_text next_present next_dist next_type next_text").split()

def read_rows(path):
    if path.suffix == ".csv":
        with path.open(newline="", encoding="utf-8") as stream:
            for r in csv.DictReader(stream):
                yield {**r, **{k: int(r[k]) for k in ("seg", "target", "current_dist", "current_type", "next_dist", "next_type")},
                       **{k: float(r[k]) for k in ("time", "deadline")},
                       **{k: r[k].lower() == "true" for k in ("pre_valid", "current_present", "next_present")}}
        return
    # Use the recording's own cereal schema, not guessed wire offsets.
    from cereal import log
    with zipfile.ZipFile(path) as archive:
        for name in archive.namelist():
            if not name.endswith("--rlog.zst"):
                continue
            seg = int(name.split("--")[-2])
            data = subprocess.run(["zstd", "-dq"], input=archive.read(name), check=True, capture_output=True).stdout
            for event in log.Event.read_multiple_bytes(data):
                if event.which() != "carrotNavi":
                    continue
                n = event.carrotNavi
                sp = n.speed
                t = event.logMonoTime
                c, f = n.guidanceCurrent, n.guidanceNext
                yield dict(seg=seg, time=t / 1e9, session=n.sessionId,
                           pre_valid=bool(sp.meta.present and sp.preAdjustValid and
                                          t < sp.preAdjustDeadlineMonoTimeNanos),
                           target=sp.preAdjustKph, deadline=sp.preAdjustDeadlineMonoTimeNanos / 1e9,
                           current_present=bool(c.meta.present), current_dist=c.distanceM,
                           current_type=c.turnType, current_text=c.mainText,
                           next_present=bool(f.meta.present), next_dist=f.distanceM,
                           next_type=f.turnType, next_text=f.mainText)

def audit(rows):
    groups = collections.defaultdict(list)
    counts = collections.Counter()
    for r in rows:
        counts["navigation_samples"] += 1
        counts["valid_pre"] += int(r["pre_valid"])
        counts["pre_current_within_800"] += int(r["pre_valid"] and r["current_present"] and 0 < r["current_dist"] <= 800)
        counts["pre_next_within_800"] += int(r["pre_valid"] and r["next_present"] and 0 < r["next_dist"] <= 800)
        groups[r["seg"], r["session"]].append(r)
    transitions = []
    for (seg, session), group in groups.items():
        group.sort(key=lambda r: r["time"])
        for a, b in zip(group, group[1:]):
            dt = b["time"] - a["time"]
            if not session or not 0 < dt <= 1:
                continue  # never bridge unobserved gaps or session changes
            if a["pre_valid"] and not b["pre_valid"]:
                transitions.append(dict(segment=seg, gap_sec=round(dt, 3),
                    prior_target=a["target"], prior_deadline_remaining_sec=round(a["deadline"] - b["time"], 3),
                    next_present=b["next_present"], next_distance_m=b["next_dist"],
                    next_type=b["next_type"], current_present=b["current_present"]))
    return {"counts": dict(counts), "withdrawals": transitions,
            "limitations": ["distance is maneuver distance, not verified exit distance",
                            "no selected-exit identity or controller output is inferred",
                            "offline only; never reuse withdrawn PRE"]}

def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("recording", type=Path)
    p.add_argument("--export-csv", type=Path)
    args = p.parse_args()
    rows = list(read_rows(args.recording))
    if args.export_csv:
        with args.export_csv.open("w", newline="", encoding="utf-8") as out:
            w = csv.DictWriter(out, fieldnames=FIELDS)
            w.writeheader()
            w.writerows(rows)
    print(json.dumps(audit(rows), ensure_ascii=False, indent=2))

if __name__ == "__main__":
    main()
