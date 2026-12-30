"""On-demand measurements for the encrypted cockpit channel only."""
import logging
import math
import time

from .scene116 import instruments

LOG = logging.getLogger(__name__)


class Readout:
  def __init__(self, root, params):
    self.sm = self.evidence = self.review = None
    self.root, self.params = root, params
    self.next_poll = self.next_review = 0.
    self.measured = None

  def fix(self):
    now = time.monotonic()
    self.measured = None
    if now < self.next_poll:
      return None
    try:
      if self.sm is None:
        from openpilot.cereal import messaging
        self.sm = messaging.SubMaster(['gpsLocation', 'gpsLocationExternal', 'carState', 'carControl',
                                       'selfdriveState', 'controlsState', 'carrotMan', 'navInstructionCarrot',
                                       'navInstruction', 'carrotNavi'])
      sm = self.sm
      sm.update(0)
      now = time.monotonic()
      rows = []
      for key in ('gpsLocation', 'gpsLocationExternal'):
        stamp = sm.logMonoTime[key]*1e-9
        if not sm.valid[key] or not 0 <= now-stamp < 2:
          continue
        g = sm[key]
        if not g.hasFix or not g.unixTimestampMillis:
          continue
        row = dict(hasFix=True, receiver=key, unixTimestampMillis=g.unixTimestampMillis, ageMs=round((now-stamp)*1000))
        values = {k: getattr(g, k) for k in ('latitude', 'longitude', 'speed', 'bearingDeg',
                                             'horizontalAccuracy', 'bearingAccuracyDeg')}
        if (all(map(math.isfinite, values.values())) and abs(g.latitude) <= 85.05113 and abs(g.longitude) <= 180
            and 0 < g.horizontalAccuracy and 0 <= g.speed):
          rows.append((stamp, dict(row, **values)))
      if rows:
        self.measured = max(rows, key=lambda x: x[0])
        return self.measured[1]
    except Exception:
      self.sm = None
      self.next_poll = now + 5.
      LOG.exception("SR readout unavailable")

  def meters(self):
    sm, now = self.sm, time.monotonic()
    if sm is None:
      return {}
    data = instruments(sm, now)
    if self.params is not None and now >= self.next_review:
      try:
        self._review(sm, now, data)
      except Exception:
        self.evidence = self.review = None
        self.next_review = now + 10.
        LOG.exception("SR advisory preview unavailable")
    return data

  def _review(self, sm, now, data):
    from openpilot.selfdrive.carrot.carrot_navi_control import parse_carrot_navi_control
    from .ramp116 import ExitReview, RampExitEvidence, read_config
    if not (sm.valid['carrotMan'] and 0 <= now-sm.logMonoTime['carrotMan']*1e-9 < .5
            and sm['carrotMan'].externalRouteActive and sm.valid['carrotNavi'] and sm['carrotNavi'].connected):
      self.evidence = self.review = None
      return
    if self.evidence is None:
      self.evidence, self.review = RampExitEvidence(), ExitReview(self.root)
    config = read_config(self.params, review=self.review.pre, sm=sm)
    native = self.evidence.observe(sm, parse_carrot_navi_control(sm['carrotNavi']),
                                   config['AutoNaviSpeedCtrlMode'] > 0, int(now*1e9))
    result = self.review.sample(self.evidence, self.measured, sm['carState'], now, config,
                                native if self.evidence.reason == 'proposal' else None)
    if result:
      data['rampPreview'] = result
