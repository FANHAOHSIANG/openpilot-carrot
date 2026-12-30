"""Offline PRE checks. Run with PYTHONPATH pointing to the tested openpilot checkout."""
import importlib.util
import math
from pathlib import Path
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

from openpilot.selfdrive.carrot import sr_exit_pre as pre

spec = importlib.util.spec_from_file_location('guidance', Path(pre.__file__).parent/'server/features/sr108/guidance.py')
guidance = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guidance)


class SM(dict):
  pass


class GateTest(unittest.TestCase):
  def setUp(self):
    self.now = 100_000_000_000
    self.feed = guidance.Feed(lambda: self.now*1e-9)
    self.owner = object()
    self.seq = 0
    self.path = [[121., 24.+25*n/110900] for n in range(61)]

    def step(n, action, direction='straight'):
      return dict(type=action, at=n, modifier=direction, action=action, road='private', seconds=30.)

    self.plan = guidance.Plan(dict(path=self.path, profile=[[0,110,'motorway','road'], [40,60,'motorway','ramp']],
                                   steps=[step(0,'depart'), step(40,'off ramp','right'), step(60,'arrive')]))
    self.exit = pre.SRExit()
    self.exit.reader = NS(sample=lambda _: self.feed.exit_snapshot(diag=True))
    self.sm = SM(carState=NS(vEgo=110/3.6, canValid=True, canTimeout=False, gearShifter='drive', standstill=False,
                             brakePressed=False, gasPressed=False),
                 carControl=NS(longActive=True), selfdriveState=NS(enabled=True), carrotNavi=NS(connected=False),
                 gpsLocation=NS(longitude=121., latitude=24., bearingDeg=0., horizontalAccuracy=3.,
                                bearingAccuracyDeg=3., hasFix=True, speed=110/3.6))
    self.sm.valid = {k: True for k in self.sm}
    self.sm.alive = {k: True for k in self.sm}
    self.sm.logMonoTime = {k: self.now for k in self.sm}

  def locate(self, pos, *, offset=0., heading=0., dt=.25, paired=True, gps_lag=0, extra=0., state='active'):
    self.now += round(dt*1e9)
    self.seq += 1
    gps = self.sm['gpsLocation']
    gps.latitude = 24.+(pos+extra)/110900
    gps.longitude = 121.+offset/(111320*math.cos(math.radians(gps.latitude)))
    gps.bearingDeg = heading
    self.sm.logMonoTime = {k: self.now for k in self.sm}
    self.sm.logMonoTime['gpsLocation'] -= round(gps_lag*1e9)
    self.feed.update(self.owner, self.plan, 1, dict(generation=1, state=state, sequence=self.seq, ageMs=0,
                                                   segment=int(pos//25), fraction=(pos%25)/25))
    self.feed.data['paired'] = paired

  def tick(self):
    return self.exit.update(self.sm, 'gpsLocation', self.now, 1.2, 6.)

  def rejected(self, reason):
    self.assertEqual(self.tick(), pre.NO_LIMIT_KPH)
    self.assertEqual(self.exit.diag['reason'], reason)
    self.assertNotIn('private', str(self.exit.diag))
    self.assertNotIn(self.plan.token, str(self.exit.diag))

  def confirm(self, pos=450.):
    for i in (2,1):
      self.locate(pos-i*.25*self.sm['carState'].vEgo)
      self.rejected('checking')
      self.assertEqual(self.exit.diag['count'], 3-i)
    self.locate(pos)

  def test_diagnostic_header(self):
    with patch.object(pre.http.client,'HTTPConnection') as connection:
      reply = connection.return_value.getresponse.return_value
      reply.status = 200
      reply.read.return_value = b'{"reject":"no_route"}'
      self.assertEqual(pre.read_exit(), {'reject':'no_route'})
      headers = connection.return_value.request.call_args.kwargs['headers']
      self.assertEqual(headers, {'X-SR-Exit':'1', 'X-SR-Exit-Diag':'1', 'X-SR-Guidance':'1'})

  def test_no_diagnostic_data_to_legacy_clients(self):
    self.assertEqual(self.feed.exit_snapshot(), {})
    self.rejected('no_route')
    for state in ('waiting','off_route','replanning'):
      self.locate(448., state=state)
      self.assertEqual(self.feed.exit_snapshot(), {})
      self.assertEqual(self.feed.exit_snapshot(diag=True), {'reject':state})
      self.rejected(state)
    self.locate(448., paired=False)
    self.assertEqual(self.feed.exit_snapshot(), {})
    self.rejected('unpaired')
    self.locate(448.)
    self.assertEqual(self.feed.exit_snapshot(), self.feed.exit_snapshot(diag=True))
    self.now += 1_300_000_000
    self.sm.logMonoTime = {k:self.now for k in self.sm}
    self.assertEqual(self.feed.exit_snapshot(), {})
    self.rejected('route_stale')

  def test_invalid_profile(self):
    self.locate(80.)
    self.rejected('too_far')
    self.locate(1090.)
    self.rejected('no_exit')
    self.locate(480.)
    self.plan.steps[1]['type'] = 'fork'
    self.rejected('not_ramp')
    self.plan.steps[1]['type'] = 'off ramp'
    self.plan.geometry['profile'][0][2] = 'residential'
    self.rejected('road_type')
    self.plan.geometry['profile'][0][2] = 'motorway'
    self.plan.geometry['profile'][0][1] = 85
    self.rejected('invalid_limit')
    self.plan.geometry.pop('profile')
    self.rejected('no_profile')
    self.assertEqual(self.feed.exit_snapshot(), {})

  def test_position_rejects_and_no_stale_data(self):
    for lateral in (7.05,8,9,10,11,12):
      self.locate(452., offset=lateral)
      self.rejected('lateral')
      d = self.exit.diag
      self.assertEqual(d['count'], 0)
      self.assertEqual(d['gpsAccDm'], 30)
      self.assertEqual(d['routeM'], 548)
      self.assertNotIn('distanceM', d)
      self.assertAlmostEqual(d['lateralDm']/10,lateral,delta=.051)
    self.locate(452., offset=6.95)
    self.rejected('checking')
    self.locate(452., heading=16.)
    self.rejected('heading')
    self.assertEqual(self.exit.diag['headingDeg'], 16)
    self.locate(452., extra=14)
    self.rejected('progress')
    self.locate(452., extra=100)
    self.rejected('no_projection')
    self.locate(452., gps_lag=.9)
    self.rejected('gps_stale')
    self.assertEqual(self.exit.diag, dict(reason='gps_stale', gpsAgeMs=900, count=0))
    self.sm['carState'].gasPressed = True
    self.rejected('gas')
    self.assertEqual(self.exit.diag, dict(reason='gas', count=0))
    self.exit.reset()
    self.assertEqual(self.exit.diag, dict(reason='inactive', count=0))

  def test_control_and_quality_vetoes(self):
    self.locate(470.)
    for group, field, bad, reason in [
      ('carState','brakePressed',True,'brake'), ('carState','canTimeout',True,'can'),
      ('carState','gearShifter','park','gear'), ('carState','standstill',True,'standstill'),
      ('carControl','longActive',False,'long_inactive'), ('selfdriveState','enabled',False,'disengaged'),
      ('carrotNavi','connected',True,'external_nav'), ('gpsLocation','hasFix',False,'gps_invalid'),
      ('gpsLocation','horizontalAccuracy',5.1,'gps_accuracy'), ('gpsLocation','bearingAccuracyDeg',16,'gps_heading'),
      ('gpsLocation','speed',12.,'gps_speed'), ('gpsLocation','horizontalAccuracy',math.nan,'gps_accuracy')]:
      with self.subTest(field=field):
        with patch.object(self.sm[group], field, bad):
          self.rejected(reason)
    self.sm.alive['carState'] = False
    self.rejected('car_stale')

  def test_latched_gap_is_unrounded(self):
    self.confirm()
    with patch.object(pre, 'calculate_current_speed', return_value=88.0):
      self.assertLess(self.tick(),pre.NO_LIMIT_KPH)
      self.assertEqual(self.exit.diag['reason'], 'exit_rate')
      self.assertEqual(self.exit.diag['count'], 3)
      self.assertEqual(self.exit.diag['distanceM'], 550)
      self.assertEqual(self.exit.diag['targetKph'], 60)
      self.assertEqual(self.exit.diag['mainKph'], 110)
      self.assertEqual(self.exit.diag['proposalKph'], 88)
      self.assertEqual(self.exit.diag['gapBp'], 2000)
    with patch.object(pre, 'calculate_current_speed', return_value=87.999):
      self.rejected('gap_over_limit')
      self.assertEqual(self.exit.diag['gapBp'], 2000)
    with patch.object(pre, 'calculate_current_speed', return_value=100.):
      self.rejected('session_latched')
      self.assertEqual(self.exit.diag['gapBp'], 909)
    self.sm['carState'].brakePressed = True
    self.rejected('brake')
    self.assertNotIn('gapBp',self.exit.diag)
    self.assertTrue(self.exit.schedule.guard.blocked)

  def test_retry_with_unmodified_distance_law(self):
    # Measured speed drops independently while the same guided ramp approaches.
    pos = 622.
    self.confirm(pos)
    self.rejected('gap_over_limit')
    self.assertGreater(self.exit.diag['gapBp'], 2000)
    for i, kph in enumerate((108.5, 107., 105.5), 1):
      pos += (kph+.75)/3.6*.25
      self.sm['carState'].vEgo = self.sm['gpsLocation'].speed = kph/3.6
      self.locate(pos)
      if i < 3:
        self.rejected('session_latched')
        self.assertEqual(self.exit.schedule.guard.retry_count, i)
      else:
        self.assertAlmostEqual(self.tick(), kph)
        self.assertEqual(self.exit.diag['reason'], 'exit_rate')
      self.assertLess(self.exit.diag['gapBp'], 2000)

  def test_retry_counts_only_paired_route_progress_and_gps(self):
    self.confirm()
    guard = self.exit.schedule.guard
    with patch.object(pre, 'calculate_current_speed', return_value=90.):
      self.assertEqual(self.tick(), 110.)
    # A gap can cross the threshold between app packets.
    with patch.object(pre, 'calculate_current_speed', return_value=87.99):
      self.rejected('gap_over_limit')
    with patch.object(pre, 'calculate_current_speed', return_value=88.):
      for i in range(3):
        if i:
          self.locate(450+i*7.64)
        for _ in range(10):
          self.rejected('session_latched')
          self.assertEqual(guard.retry_count, i)
      self.locate(450+3*7.64, gps_lag=.25, extra=-7.64)
      self.rejected('session_latched')  # New progress, old fix.
      self.assertEqual(guard.retry_count, 2)
      self.sm['gpsLocation'].latitude += 7.64/110900
      self.sm.logMonoTime['gpsLocation'] = self.now
      self.assertEqual(self.tick(), 110.)
      self.assertFalse(guard.blocked)
      self.assertIsNone(guard.rejected_pair)
      self.locate(450+4*7.64)
      self.assertAlmostEqual(self.tick(), 109.25)

  def test_retry_interrupted_by_nav_or_gps_veto(self):
    for fault in ('through', 'fork', 'off_route', 'waiting', 'replanning', 'gps', 'external', 'brake', 'no_route', 'passed'):
      with self.subTest(fault=fault):
        self.setUp()
        self.confirm()
        guard = self.exit.schedule.guard
        with patch.object(pre, 'calculate_current_speed', return_value=80.):
          self.rejected('gap_over_limit')
        with patch.object(pre, 'calculate_current_speed', return_value=95.):
          for pos in (457.64, 465.28):
            self.locate(pos)
            self.rejected('session_latched')
          self.assertEqual(guard.retry_count, 2)
          for pos in (473., 481., 489.):
            state = fault if fault in ('off_route', 'waiting', 'replanning') else 'active'
            self.locate(1030. if fault == 'passed' else pos, state=state, offset=12. if fault == 'gps' else 0.)
            if fault in ('through', 'fork'):
              self.plan.steps[1]['type'] = 'continue' if fault == 'through' else 'fork'
            elif fault == 'external':
              self.sm['carrotNavi'].connected = True
            elif fault == 'brake':
              self.sm['carState'].brakePressed = True
            elif fault == 'no_route':
              self.feed.release(self.owner)
            self.assertEqual(self.tick(), pre.NO_LIMIT_KPH)
            self.assertEqual(guard.retry_count, 0)
            self.assertIsNone(self.exit.schedule.value)

  def test_new_exit_same_plan_does_not_inherit_lock_or_votes(self):
    # Same plan, a later road-to-ramp boundary after rejoining the mainline.
    self.plan.steps.insert(2, dict(self.plan.steps[1], at=56))
    self.plan.geometry['profile'].extend([[42, 110, 'motorway', 'road'], [56, 60, 'motorway', 'ramp']])
    self.plan = guidance.Plan(self.plan.geometry)
    self.confirm()
    with patch.object(pre, 'calculate_current_speed', return_value=80.):
      self.rejected('gap_over_limit')
    with patch.object(pre, 'calculate_current_speed', return_value=90.):
      self.locate(458.)
      self.rejected('session_latched')
      self.assertEqual(self.exit.schedule.guard.retry_count, 1)
      self.confirm(pos=1150.)
      self.assertEqual(self.tick(), 110.)
      self.assertIsNone(self.exit.schedule.guard.rejected_pair)

  def test_frozen_and_bad_timing(self):
    self.locate(480.)
    self.rejected('checking')
    self.rejected('checking')
    self.assertEqual(self.exit.diag['count'],1)
    self.locate(480.)
    self.rejected('motion')
    self.locate(490.)
    self.rejected('checking')
    self.locate(491.,dt=.05)
    self.rejected('timing')

  def test_malformed_replies(self):
    self.locate(430.)
    valid = self.feed.exit_snapshot()
    for row in (None, {}, 'bad', {'reject':'private'}, {'reject':['private']}, {'reject':None},
                {'token':123}, dict(valid, window=None), dict(valid, window=[[],[]]),
                dict(valid, reject='private'), dict(valid, pos=math.nan), dict(valid, limit=math.inf)):
      with self.subTest(keys=type(row)):
        self.exit.reader = NS(sample=lambda _:row)
        self.assertEqual(self.tick(),pre.NO_LIMIT_KPH)
        self.assertEqual(self.exit.diag['count'],0)
        self.assertNotIn('private',str(self.exit.diag))
        self.assertNotIn(self.plan.token,str(self.exit.diag))


if __name__ == '__main__':
  unittest.main()
