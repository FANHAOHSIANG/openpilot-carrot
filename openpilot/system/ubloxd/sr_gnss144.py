"""Small paired display preferences. No command can reset the live receiver."""
import json
import os
import tempfile
from pathlib import Path

ROOT = Path(os.environ.get('CARROT_DATA_DIR', '/data/carrot')) / 'state'
PREF = ROOT / 'sr-gnss144.json'
STATUS = Path('/dev/shm/sr-gnss144.json')
MODES = ('auto', 'beidou', 'glonass', 'stock')


def read(path):
  try:
    data = json.loads(path.read_text())
    return data if isinstance(data, dict) else {}
  except (OSError, ValueError):
    return {}


def write(path, data):
  path.parent.mkdir(parents=True, exist_ok=True)
  with tempfile.NamedTemporaryFile(mode='w', dir=path.parent, delete=False) as output:
    try:
      json.dump(data, output, allow_nan=False)
      output.flush()
      os.replace(output.name, path)
    finally:
      Path(output.name).unlink(missing_ok=True)


def mode():
  val = read(PREF).get('mode')
  return val if val in MODES else 'auto'


def publish(requested, applied, decision=None):
  try:
    write(STATUS, dict(pid=os.getpid(), requested=requested, applied=applied, decision=decision))
  except OSError:
    pass


def paired(command, sample=None):
  # Reachable only from the SR authenticated GPS socket, never the Mac observer.
  saved = mode()
  if command != 'get':
    if command not in MODES:
      return {'error': 'invalid'}
    if command != saved:
      try:
        write(PREF, {'mode': command})
      except OSError:
        return {'error': 'storage'}
      saved = command
  status = read(STATUS)
  pid = status.get('pid')
  if type(pid) is not int or not Path(f'/proc/{pid}').exists():
    status = {}
  active = status.get('applied')
  if (command == 'get' and isinstance(sample, dict) and active in ('beidou', 'glonass')
      and sample.get('active') == active and sample.get('pid') == pid and summary(sample.get('median'))):
    import time
    file = ROOT / ('sr-' + active + '-quality.json')
    last = read(file).get('at', 0)
    if not isinstance(last, (int, float)) or time.time() - last >= 90 or time.time() < last:
      write(file, {'at': time.time(), 'median': sample['median']})
  return dict(mode=saved, applied=active, requested=status.get('requested'),
              decision=status.get('decision'), session=status.get('pid'), quality=compare())


def summary(value):
  return (isinstance(value, list) and len(value) == 3 and
          all(type(x) in (int, float) and 0 <= x <= lim for x, lim in zip(value, (25, 45, 25))))


def compare():
  import time
  now = time.time()
  values = {}
  for name in ('beidou', 'glonass'):
    row = read(ROOT / ('sr-' + name + '-quality.json'))
    at = row.get('at')
    if type(at) in (int, float) and 0 <= now - at <= 14 * 86400 and summary(row.get('median')):
      values[name] = row['median']
  return values


def recommend(decided, fallback):
  # Never override too few observed BeiDou satellites or an explicit selection.
  if not decided or fallback != 'beidou':
    return fallback
  q = compare()
  if len(q) == 2:
    b, g = q['beidou'], q['glonass']
    if all(y <= x for x,y in zip(b,g)) and sum(x-y >= max(min_gap, .15*x)
        for x,y,min_gap in zip(b,g,(.3,.4,.3))) >= 2:
      return 'glonass'
  return fallback
