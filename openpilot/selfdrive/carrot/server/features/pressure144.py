"""Admission for optional display work only. No changes to the system low-memory event."""
import time


class DisplayPressure:
  def __init__(self):
    self.next_sample = 0.
    self.remaining = None
    self.hold_until = 0.

  @staticmethod
  def available():
    try:
      with open('/proc/meminfo', encoding='ascii') as stream:
        rows = {}
        for line in stream:
          key, _, value = line.partition(':')
          if key in ('MemTotal', 'MemAvailable'):
            rows[key] = int(value.split()[0])
            if len(rows) == 2:
              break
      total, free = rows['MemTotal'], rows['MemAvailable']
      if 0 <= free <= total and total > 0:
        return free / total
    except (OSError, KeyError, ValueError, IndexError):
      pass
    return None

  def allow(self, *, running=False, observer=False):
    now = time.monotonic()
    if now < self.hold_until:
      return False
    if now >= self.next_sample:
      self.remaining = self.available()
      self.next_sample = now + .5
    if self.remaining is None:
      return False
    # Reserve headroom for the driving model. Do not let a worker which
    # just released memory relaunch at the next SR poll.
    minimum = (.13 if not running else .12) if observer else (.125 if not running else .11)
    if self.remaining <= minimum:
      self.hold_until = now + (30 if running else 5)
      return False
    return True
