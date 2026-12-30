"""Selected offline route -> C4 GPS -> PRE arbitration -> planner speed cap. No vehicle I/O."""
import ast
from bisect import bisect_right
import json
import runpy
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

from openpilot.selfdrive.carrot import carrot_serv
from openpilot.selfdrive.carrot.carrot_man_input import get_carrot_man
from openpilot.selfdrive.carrot.sr_exit_pre import ExitReader, SRExit


# Exercise the actual pure guidance module without starting the unrelated
# Carrot Web feature registry in the sparse portable environment.
guidance = runpy.run_path(str(Path(__file__).resolve().parents[1] / 'server/features/sr108/guidance.py'))
Feed, Plan = guidance['Feed'], guidance['Plan']


class Bus(dict):
  pass


class Trip:
  def __init__(self, limit=70, main=110, kind='off ramp'):
    self.now = 100.
    self.owner = object()
    self.feed = Feed(lambda: self.now)
    self.plan = Plan(dict(path=[[121., 24.+i*10/110900] for i in range(151)],
                          steps=[dict(at=i, type=t, modifier='slight right', road='測試出口', action=t, seconds=15.)
                                 for i, t in [(0, 'depart'), (100, kind), (150, 'arrive')]],
                          profile=[[0, main, 'motorway', 'road'], [100, limit, 'trunk', 'ramp']]))
    self.seq = 0
    self.pre = SRExit()
    self.pre.reader.sample = lambda now: self.feed.exit_snapshot()

  def frame(self, distance, speed=30., *, state='active', paired=True, age=0):
    self.now += .5
    self.seq += 1
    p = self.plan
    pos = p.turns[1]-distance
    index = bisect_right(p.metres, pos)-1
    part = (pos-p.metres[index])/(p.metres[index+1]-p.metres[index])
    result = self.feed.update(self.owner, p, 1, dict(generation=1, state=state, sequence=self.seq,
                                                  ageMs=age, segment=index, fraction=part))
    assert 'error' not in result
    if state == 'active' and paired:
      self.feed.data['paired'] = True
    sm = Bus()
    for name in ('carState', 'carControl', 'selfdriveState', 'gpsLocationExternal', 'carrotNavi', 'modelV2'):
      sm[name] = getattr(carrot_serv.messaging.new_message(name), name)
    sm.valid = dict.fromkeys(sm, True)
    sm.alive = dict.fromkeys(sm, True)
    sm.alive['navInstruction'] = False
    sm.updated = dict.fromkeys(sm, True)
    sm.logMonoTime = dict.fromkeys(sm, round(self.now*1e9))
    car = sm['carState']
    car.canValid, car.gearShifter, car.vEgo, car.vCruise = True, 'drive', speed, 115.
    sm['carControl'].longActive = sm['selfdriveState'].enabled = True
    sm['selfdriveState'].distanceTraveled = pos
    fix = sm['gpsLocationExternal']
    fix.hasFix, fix.latitude, fix.longitude = True, 24.+pos/110900, 121.
    fix.horizontalAccuracy, fix.bearingAccuracyDeg, fix.speed = 2., 3., speed
    return sm

  def speed(self, sm):
    return self.pre.update(sm, 'gpsLocationExternal', round(self.now*1e9), 1.2, 6)


def test_route_and_lease():
  trip = Trip()
  for state in ('waiting', 'off_route', 'replanning'):
    trip.frame(400, state=state)
    assert not trip.feed.exit_snapshot()
  trip.frame(400, paired=False)
  assert not trip.feed.exit_snapshot()
  trip.frame(400, age=1300)
  assert not trip.feed.exit_snapshot()
  trip.frame(400)
  row = trip.feed.exit_snapshot()
  assert row['main'] == 110 and row['limit'] == 70 and len(row['window']) <= 81
  assert 'target' not in row and 'cap' not in row
  trip.now += 1.21
  assert not trip.feed.exit_snapshot()
  trip.frame(350)
  trip.feed.release(trip.owner)
  assert not trip.feed.exit_snapshot()


@pytest.mark.parametrize('failure', ['turn', 'fork', 'main85', 'missing', 'not_ramp', 'wrong_index',
                                     'gap', 'equal', 'bad36', 'reverse', 'nearby', 'past'])
def test_requires_unambiguous_upcoming_exit(failure):
  trip = Trip()
  profile = trip.plan.geometry['profile']
  if failure in ('turn', 'fork'):
    trip.plan.steps[1]['type'] = failure
  elif failure == 'main85':
    profile[0][1] = 85
  elif failure == 'missing':
    profile[1][1] = None
  elif failure == 'not_ramp':
    profile[1][3] = 'road'
  elif failure == 'wrong_index':
    profile[1][0] += 1
  elif failure == 'gap':
    profile.insert(1, [95, None, '', ''])
  elif failure == 'equal':
    profile[1][1] = 110
  elif failure == 'bad36':
    profile[1][1] = 36
  elif failure == 'reverse':
    trip.plan.steps[1]['modifier'] = 'uturn'
  trip.frame({'nearby': 860, 'past': -5}.get(failure, 400))
  assert not trip.feed.exit_snapshot()


@pytest.mark.parametrize('fault', ['gas', 'brake', 'gear', 'can', 'control', 'inactive', 'expired', 'gps', 'heading',
                                   'lateral', 'progress', 'jump', 'wrong_speed', 'amap', 'lost', 'replan', 'sequence',
                                   'stale_gps', 'unsupported', 'corrupt', 'route_change', 'end'])
def test_immediate_withdrawal(fault):
  t = Trip()
  for x in (405, 390, 375, 360):
    last = t.speed(t.frame(x))
  assert 90 < last < 108
  sm = t.frame(320 if fault == 'jump' else 345)
  gps = sm['gpsLocationExternal']
  if fault == 'gas':
    sm['carState'].gasPressed = True
  elif fault == 'brake':
    sm['carState'].brakePressed = True
  elif fault == 'gear':
    sm['carState'].gearShifter = 'reverse'
  elif fault == 'can':
    sm['carState'].canTimeout = True
  elif fault == 'control':
    sm['carControl'].longActive = False
  elif fault == 'inactive':
    sm['selfdriveState'].enabled = False
  elif fault == 'expired':
    sm.logMonoTime['carControl'] -= 400_000_000
  elif fault == 'gps':
    gps.hasFix = False
  elif fault == 'heading':
    gps.bearingDeg = 180.
  elif fault == 'lateral':
    gps.longitude += .0002
  elif fault == 'progress':
    gps.latitude += .0003
  elif fault == 'wrong_speed':
    gps.speed = 20.
  elif fault == 'amap':
    sm['carrotNavi'].connected = True
  elif fault == 'lost':
    t.pre.reader.sample = lambda now: None
  elif fault == 'replan':
    t.feed.data['state'] = 'replanning'
  elif fault == 'sequence':
    t.feed.sequence -= 2
  elif fault == 'stale_gps':
    sm.logMonoTime['gpsLocationExternal'] -= 900_000_000
  elif fault == 'unsupported':
    gps.horizontalAccuracy = float('nan')
  elif fault == 'corrupt':
    t.pre.reader.sample = lambda now: {'token': 'unknown'}
  elif fault == 'route_change':
    t.plan.token = 'f'*32
  elif fault == 'end':
    t.feed.release(t.owner)
  assert t.speed(sm) == 250
  assert t.pre.schedule.value is None


def test_no_duplicate_votes_and_gap_latch():
  t = Trip()
  sm = t.frame(405)
  for _ in range(20):
    assert t.speed(sm) == 250
  assert t.pre.count == 1
  assert t.speed(t.frame(390)) == 250
  assert t.speed(t.frame(375)) == 108
  t = Trip()
  for x in (170, 155, 140):
    assert t.speed(t.frame(x)) == 250
  assert t.pre.schedule.guard.blocked
  t.pre.reset()
  for x in (125, 115, 105):
    assert t.speed(t.frame(x, speed=20.)) == 250
  assert t.pre.schedule.guard.blocked
  t.plan.token = 'a'*32
  assert [t.speed(t.frame(x, speed=20.)) for x in (95, 85, 75)] == [250, 250, 72]


class Params:
  def __init__(self, *args):
    pass

  values = dict(AutoNaviSpeedCtrlMode=1, AutoNaviSpeedSafetyFactor=100, AutoNaviSpeedDecelRate=120,
                AutoTurnControlTurnEnd=6, TurnSpeedControlMode=2, AutoCurveSpeedLowerLimit=30, SROfflineExitPre=1)

  def get(self, key):
    if key == 'PreSpeedGapPercent':
      return self.values.get(key)
    return str(self.values.get(key, 0))

  def get_int(self, key):
    return int(self.get(key))

  def get_float(self, key):
    return float(self.get(key))

  def get_bool(self, key):
    return bool(self.get_int(key))


def planner_input():
  # Run the actual consumer, isolating the native MPC/Params imports like the portable service.
  file = Path(__file__).resolve().parents[1]/'carrot_functions.py'
  method = next(n for n in ast.walk(ast.parse(file.read_text()))
                if isinstance(n, ast.FunctionDef) and n.name == '_update_carrot_man')
  env = dict(get_carrot_man=get_carrot_man)
  exec(compile(ast.Module(body=[method], type_ignores=[]), str(file), 'exec'), env)
  return env['_update_carrot_man']


@pytest.mark.parametrize('setting, expected', [(None, 20), ('17', 17), (10, 10), (21, 10), ('invalid', 10)])
def test_service_gap_snapshot(monkeypatch, setting, expected):
  monkeypatch.setattr(carrot_serv, 'Params', Params)
  monkeypatch.setitem(Params.values, 'PreSpeedGapPercent', setting)
  trip = Trip()
  monkeypatch.setattr(carrot_serv.time, 'monotonic_ns', lambda: round(trip.now*1e9))
  monkeypatch.setattr(ExitReader, 'sample', lambda self, now: trip.feed.exit_snapshot())

  def start():
    service = carrot_serv.CarrotServ()
    assert service.sr_exit is None
    service._update_gps = lambda *args: 0.
    service.update_nav_instruction = lambda sm: None
    service.update_auto_turn = lambda *a, **kw: (250., 'none', 250., 0.)
    return service

  def first_frame(service, distance, limit):
    sent = {}
    pm = NS(send=lambda name, msg: sent.update({name: msg}))
    service.update_navi('', trip.frame(distance), pm, 250., [], [], 250., 'gpsLocationExternal')
    assert service.exit_schedule.guard.percent == service.sr_exit.schedule.guard.percent == limit
    assert sent['carrotMan'].carrotMan.preDiag.limitBp == limit * 100

  service = start()
  # Offline PRE is created only on demand, and inherits the startup value.
  monkeypatch.setitem(Params.values, 'PreSpeedGapPercent', 19)
  first_frame(service, 405, expected)
  assert service.exit_schedule.guard is not service.sr_exit.schedule.guard
  # A blocked connection must not block the independent offline route.
  assert service.exit_schedule.guard.admit('a', 110., 70.) == 250
  assert service.sr_exit.schedule.guard.admit('a', 110., 105.) == 105
  service.update_params()
  assert service.exit_schedule.guard.percent == service.sr_exit.schedule.guard.percent == expected
  assert service.exit_schedule.guard.admit('a', 110., 105.) == 250
  first_frame(start(), 390, 19)


def test_real_schema_service_to_planner(monkeypatch):
  trip = Trip()
  monkeypatch.setattr(carrot_serv, 'Params', Params)
  monkeypatch.setattr(carrot_serv.time, 'monotonic_ns', lambda: round(trip.now*1e9))
  monkeypatch.setattr(ExitReader, 'sample', lambda self, now: json.loads(json.dumps(trip.feed.exit_snapshot())))
  svc = carrot_serv.CarrotServ()
  svc._update_gps = lambda *args: 0.
  svc.update_nav_instruction = lambda sm: None
  svc.update_auto_turn = lambda *a, **kw: (250., 'none', 250., 0.)
  sent = {}
  pm = NS(send=lambda name, msg: sent.update({name: msg}))
  planner = NS(trafficState_carrot=0, signal_detection_suspended=False)
  consume = planner_input()

  def run(distance, other=250.):
    sm = trip.frame(distance)
    svc.update_navi('', sm, pm, 250., [], [], other, 'gpsLocationExternal')
    msg = sent['carrotMan']
    assert msg.valid
    assert msg.carrotMan.preDiag.v == 1
    assert msg.carrotMan.preDiag.limitBp == 2000
    assert msg.carrotMan.preDiag.source == 'sr'
    if msg.carrotMan.desiredSource == 'pre':
      hud = msg.carrotMan.preHud
      assert (hud.source, hud.distanceM, hud.targetKph, hud.progressPct) == ('sr', distance, 70, 0)
    else:
      assert not msg.carrotMan._has('preHud')
    sm['carrotMan'] = msg.carrotMan
    sm.seen = sm.alive = sm.valid = dict(carrotMan=True)
    sm.recv_time = dict(carrotMan=carrot_serv.time.monotonic())
    target, _ = consume(planner, sm, 108., 115.)
    assert consume(planner, sm, 108., 60.)[0] <= 60
    return msg.carrotMan.desiredSource, target

  assert [run(x) for x in (405, 390, 375, 360, 345)] == [('road', 115.), ('road', 115.), ('pre', 108), ('pre', 106), ('pre', 105)]
  assert run(330, 60.) == ('route', 60)
  monkeypatch.setitem(Params.values, 'SROfflineExitPre', 0)
  assert run(315) == ('road', 115.)
  monkeypatch.setitem(Params.values, 'SROfflineExitPre', 1)
  monkeypatch.setitem(Params.values, 'AutoNaviSpeedCtrlMode', 0)
  assert all(run(x)[0] != 'pre' for x in (245, 230, 215, 200))


@pytest.mark.parametrize('limit', [40, 50, 60, 70, 80, 90])
@pytest.mark.parametrize('ratio', [1., .975])
def test_continuous_approach(limit, ratio):
  """20 Hz synthetic follower, 10 Hz GNSS, SR heartbeat every 400 ms.

  Check the schedule and source continuity, not actual vehicle dynamics.
  """
  t = Trip(limit)
  speed, acceleration, distance = 30., 0., 860.
  started = False
  prior = None
  for i in range(1800):
    now = 100+i/20
    if i % 8 == 0:
      t.now = now-.5
      sm = t.frame(distance, speed)
    t.now = now
    if i % 2 == 0:
      gps = sm['gpsLocationExternal']
      gps.latitude, gps.speed = 24.+(1000-distance)/110900, speed
      sm.logMonoTime['gpsLocationExternal'] = round(now*1e9)
    sm['carState'].vEgo = speed
    for name in ('carState', 'carControl', 'selfdriveState'):
      sm.logMonoTime[name] = round(now*1e9)
    cap = t.speed(sm)
    if distance <= 0:
      assert started and cap == 250 and not t.pre.schedule.guard.blocked
      assert prior == limit
      break
    if cap < 250 and not started:
      assert 0 < distance <= 800
      started = True
    if started and distance > 2:
      assert limit <= cap < 250
      if prior is not None:
        assert -.151 <= cap-prior <= .101
      prior = cap
    target = min(115., int(cap)*ratio)
    acceleration += .05*(max(-2., min(1., (target/3.6-speed)/1.25))-acceleration)/.35
    speed += acceleration*.05
    distance -= speed*.05
  else:
    pytest.fail('did not finish the simulated approach')


def test_800m_is_a_boundary_not_a_forced_speed():
  t = Trip(40)
  for d in (840, 825, 810, 795):
    sm = t.frame(d)
    sm['carState'].vEgo = sm['gpsLocationExternal'].speed = 30.
    assert t.speed(sm) == 250  # the distance-law cap is still above ego speed
  assert t.pre.count == 3


def test_feed_cannot_replace_car_speed_or_override_the_current_step():
  t = Trip()
  t.frame(400)
  t.feed.data.update(preKph=36, limit=36, cap=36)
  row = t.feed.exit_snapshot()
  assert row['limit'] == 70 and 'cap' not in row
  t.plan.steps.insert(1, dict(t.plan.steps[1], type='fork', at=85))
  t.plan.turns.insert(1, t.plan.metres[85])
  assert not t.feed.exit_snapshot()


def test_no_old_network_response():
  reader = ExitReader()
  reader.worker = NS(is_alive=lambda: True)
  reader.latest = (10., {'seq': 4})
  assert reader.sample(10.1) == {'seq': 4}
  assert reader.sample(10.36) is None and reader.sample(9.) is None
