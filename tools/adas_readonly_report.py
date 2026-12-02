"""Offline local rlog reader. Run on a workstation, not while driving."""
import argparse
import json
from pathlib import Path

from openpilot.selfdrive.carrot.adas_evidence import log_report

def main():
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument("logs", nargs="+", type=Path)
  args = parser.parse_args()
  from openpilot.tools.lib.logreader import LogReader
  if any(not p.is_file() for p in args.logs):
    parser.error("Only existing local files are accepted")
  # Read one segment at a time; never request a network route.
  def events():
    for path in args.logs:
      yield from LogReader(str(path.resolve()), only_union_types=True)
  print(json.dumps(log_report(events()), indent=2, ensure_ascii=False))

if __name__ == "__main__":
  main()
