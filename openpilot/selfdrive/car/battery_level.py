"""Read a battery observation if available. Never initiate a diagnostic query."""
import math
from pathlib import Path

PATH = Path('/data/carrot/battery_level.json')


def saved(car, path=PATH):
  """(asked, level) of the last start of this car."""
  from openpilot.selfdrive.carrot.bluetooth.model import read_json
  value = read_json(path)
  if not isinstance(value, dict) or value.get('car') != car:
    return False, None
  level = value.get('level')
  return True, float(level) if type(level) in (int, float) and math.isfinite(level) and 0 < level <= 1 else None
