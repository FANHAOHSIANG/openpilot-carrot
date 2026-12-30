"""Optional SR display observer. Bounded, single-flight handoff to a separately paired Mac."""
import asyncio
import base64
from concurrent.futures import ThreadPoolExecutor
import math
import secrets
import time

PROTOCOL = 'carrot-srmac116'
KINDS = frozenset(('person', 'bicycle', 'motorcycle', 'car', 'truck', 'bus'))
LEASE, PERIOD, DEADLINE, TTL = 1., .25, .35, .65


def boxes(rows):
  if not isinstance(rows, list) or len(rows) > 20:
    raise ValueError('box count')
  result = []
  for row in rows:
    if not isinstance(row, list) or len(row) != 6 or row[0] not in KINDS:
      raise ValueError('box')
    kind, x, y, w, h, score = row
    if (not all(type(n) in (float, int) and 0 <= n <= 1 for n in row[1:]) or
        min(w, h) <= 0 or x+w > 1.000001 or y+h > 1.000001):
      raise ValueError('geometry')
    if score >= .35:
      result.append((kind, (x, y, w, h)))
  return result


def age(stamp, boot):
  # Use both C4 clocks, never the time at which a Mac completed inference.
  boot_now = time.clock_gettime(time.CLOCK_BOOTTIME) if hasattr(time, 'CLOCK_BOOTTIME') else time.monotonic()
  a, b = time.monotonic()-stamp, boot_now-boot
  return max(a, b) if min(a, b) >= 0 and math.isfinite(a+b) else math.inf


def permitted(app):
  if __package__ == 'sr108':
    from cockpit_vision import allowed
  else:
    from ..cockpit_vision import allowed
  return app.get('cockpit_vision') is not None and allowed(app.get('params'))


class Broker:
  def __init__(self):
    self.viewers = {}
    self.owner = self.sample = self.pending = None
    self.state, self.streak = 'waiting', 0
    self.last_poll = self.next_capture = 0.
    self.pool = self.cameras = self.cleanup = self.deadline = None
    self.hold130 = ''
    self.epoch = self.result_ms = self.misses = 0

  def reset(self, state):
    if self.deadline:
      self.deadline.cancel()
    self.pending = self.deadline = self.sample = None
    self.state, self.streak = state, 0
    self.hold130 = 'mac' if state == 'busy' else ''
    self.epoch += 1

  def demand(self):
    now = time.monotonic()
    for owner, stamp in list(self.viewers.items()):
      if not 0 <= now-stamp < LEASE:
        del self.viewers[owner]
    if not self.viewers and (self.pending or self.sample):
      self.reset('waiting')
    return bool(self.viewers)

  def release(self, owner):
    if owner is self.owner:
      self.owner = None
      self.reset('waiting')
    if self.viewers.pop(owner, None) is not None and not self.viewers:
      self.reset('waiting')

  def view(self, owner, mode):
    self.demand()
    self.viewers[owner] = time.monotonic()
    if self.owner is None or time.monotonic()-self.last_poll > LEASE:
      return 'waiting', None
    if self.sample:
      stamp, boot, objects = self.sample
      elapsed = age(stamp, boot)
      if elapsed >= TTL-.035:
        self.reset('stale')
      elif self.streak >= (6 if mode == 'auto' else 2):
        return 'active', dict(objects=objects, lenses=['road', 'wide'], macResultMs=self.result_ms,
                              ttl=int((TTL-elapsed)*1000))
      else:
        return 'warming', None
    return self.state, None

  def consume(self, result):
    if not self.pending or not isinstance(result, dict):
      raise ValueError('unexpected result')
    ticket, pair = self.pending
    self.pending = None
    self.deadline.cancel()
    if (result.get('ticket') != ticket or age(pair.stamp, pair.boot) >= DEADLINE
        or (self.sample and (pair.stamp <= self.sample[0] or pair.boot <= self.sample[1]))):
      raise ValueError('late or repeated result')
    rows = pair.project(boxes(result.get('road')), boxes(result.get('wide')))
    elapsed = age(pair.stamp, pair.boot)
    if elapsed >= DEADLINE:
      raise ValueError('late projection')
    self.result_ms = round(elapsed*1000)
    if not self.sample or age(*self.sample[:2]) >= TTL:
      self.streak = 0
    self.sample = pair.stamp, pair.boot, rows[:24]
    self.streak = min(6, self.streak+1)
    self.state = 'active' if self.streak >= 2 else 'warming'

  def capture(self):
    from .mac_frames116 import Cameras, Busy, Unavailable
    try:
      if self.cameras is None:
        self.cameras = Cameras()
      pair = self.cameras.capture()
      self.misses = 0
      return pair
    except Busy as exc:
      return 'busy:' + str(exc) if str(exc) in ('telemetry','vehicle','heat','memory','inference','drops','camera','cpu') else 'busy'
    except Unavailable:
      # After a camerad restart a previously connected reader can keep
      # returning no frame indefinitely. Reopen only after repeated misses.
      self.misses += 1
      if self.misses >= 6:
        self.drop()
      return 'unavailable'
    except Exception:
      self.drop()
      raise

  def drop(self):
    self.misses = 0
    if self.cameras is not None:
      camera, self.cameras = self.cameras, None
      camera.close()

  def idle(self):
    self.cleanup = None
    if self.pool:
      self.pool.submit(self.drop)

  async def close(self):
    if self.cleanup:
      self.cleanup.cancel()
    self.reset('off')
    self.viewers.clear()
    if self.pool:
      try:
        await asyncio.get_running_loop().run_in_executor(self.pool, self.drop)
      finally:
        self.pool.shutdown(wait=False)
        self.pool = None

  async def poll(self, owner, req, app):
    now = time.monotonic()
    if self.owner is not owner:
      if self.owner and now-self.last_poll < 2:
        return dict(macState='busy')
      self.reset('waiting')
      self.owner = owner
    self.last_poll = now
    if not self.demand() or not permitted(app):
      self.reset('waiting')
      return dict(macState='idle')
    if req.get('ready') is not True:
      self.reset('busy')
      return dict(macState='busy')
    if 'result' in req:
      try:
        self.consume(req['result'])
      except Exception:
        self.reset('stale')
        return dict(macState='stale')
    if self.pending or now < self.next_capture:
      return dict(macState=self.state)
    loop = asyncio.get_running_loop()
    if self.pool is None:
      self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix='sr-pair')
    if self.cleanup:
      self.cleanup.cancel()
    self.cleanup = loop.call_later(3., self.idle)
    epoch = self.epoch
    self.next_capture = now + PERIOD
    try:
      pair = await loop.run_in_executor(self.pool, self.capture)
    except Exception:
      pair = 'unavailable'
    # Camera reads must never block GPS or leak a pair after the display opted out.
    if epoch != self.epoch or self.owner is not owner or not self.demand() or not permitted(app):
      return dict(macState='idle')
    if isinstance(pair, str):
      if pair.startswith('busy:'):
        self.reset('busy')
        self.hold130 = pair[5:]
        return dict(macState='busy')
      self.reset(pair)
      return dict(macState=pair)
    elapsed = age(pair.stamp, pair.boot)
    if elapsed >= DEADLINE or not all(0 < len(data) <= 102400 for data in (pair.road, pair.wide)):
      self.reset('stale')
      return dict(macState='stale')
    ticket = secrets.token_hex(16)
    payload = dict(ticket=ticket, road=base64.b64encode(pair.road).decode(), wide=base64.b64encode(pair.wide).decode())
    pair.road = pair.wide = b''
    self.pending = ticket, pair
    self.deadline = loop.call_later(DEADLINE-elapsed, self.reset, 'stale')
    if not self.streak:
      self.state = 'warming'
    return dict(macState=self.state, pair=payload)
