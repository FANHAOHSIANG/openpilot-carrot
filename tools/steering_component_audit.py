"""Read-only recorded PID component audit. No controller or vehicle imports."""
import argparse
import csv
import json
import math
import statistics

BINS = ((0, 10), (10, 20), (20, 40), (40, math.inf))


def audit(rows):
  groups = {f"{a}-{b if math.isfinite(b) else 'plus'}": [] for a, b in BINS}
  for row in rows:
    try:
      if row["lat_active"].lower() != "true" or row["driver_pressed"].lower() != "false":
        continue
      speed = float(row["speed_kph"])
      vals = tuple(float(row[k]) for k in ("pid_p", "pid_i", "pid_d", "pid_f", "pid_output", "angle_deg"))
      if not all(math.isfinite(v) for v in (speed, *vals)):
        continue
    except (KeyError, ValueError, TypeError, AttributeError):
      continue
    for (a, b), g in zip(BINS, groups.values()):
      if a <= speed < b:
        g.append(vals)
        break
  result = {}
  for key, values in groups.items():
    if not values:
      result[key] = {"samples": 0}
      continue
    p, i, d, f, output, angle = zip(*values)
    residual = [abs(o + max(-1., min(1., x+y+z+w))) for x,y,z,w,o in zip(p,i,d,f,output)]
    result[key] = {"samples": len(values), "p_rms": math.sqrt(statistics.mean(v*v for v in p)),
                   "f_rms": math.sqrt(statistics.mean(v*v for v in f)),
                   "i_range": max(i)-min(i), "angle_span_deg": max(angle)-min(angle),
                   "output_reconstruction_mae": statistics.mean(residual)}
  return {"mode": "recorded_components_only", "closed_loop_validated": False, "bins_kph": result}


if __name__ == "__main__":
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument("csv")
  args = parser.parse_args()
  with open(args.csv, newline="") as f:
    print(json.dumps(audit(csv.DictReader(f)), indent=2, allow_nan=False))
