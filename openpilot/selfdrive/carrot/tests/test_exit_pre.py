"""Exercise the advisory boundary independently of a car, controls or network."""
from types import SimpleNamespace as Obj
import pytest

from openpilot.selfdrive.carrot.carrot_navi_control import parse_carrot_navi_control
from openpilot.selfdrive.carrot.exit_pre import ExitPre
from openpilot.selfdrive.carrot.pre_advisory_guard import ExitSchedule, PreAdvisoryGuard


class Bus(dict):
  pass


def sample(i, target=90):
  t = (10+i)*10**9

  def part(**data):
    return Obj(meta=Obj(present=True, sequence=i+1, sourceTimestampMillis=t//10**6,
                        receivedMonoTimeNanos=t-1_000_000), **data)

  nav = Obj(schemaVersion=1, connected=True, sessionId='a',
            speed=part(roadLimitValid=True, roadLimitKph=110, preAdjustValid=True,
                       preAdjustDeadlineMonoTimeNanos=t+10**9, preAdjustKph=target),
            guidanceCurrent=Obj(meta=Obj(present=False)),
            guidanceNext=part(roadName='東交流道', nearDirection='東交流道', mainText='轉入東交流道',
                              turnType=101, distanceM=850-i*30),
            laneCurrent=part(roadCategoryValid=True, roadCategory=0),
            vehicle=part(virtualGps=False, speedKph=108., latitude=24., longitude=121.),
            route=part(remainingDistanceM=5000-i*30, totalDistanceM=10000),
            navigationStatus=part(guidanceActive=True, offRoute=False, routePresent=True))
  sm = Bus(carrotNavi=nav, carState=Obj(canValid=True, canTimeout=False, gearShifter='drive', vEgo=30.))
  sm.valid = sm.alive = dict.fromkeys(sm, True)
  sm.logMonoTime = dict.fromkeys(sm, t)
  return sm


def push(tracker, sm, enabled=True):
  nav = parse_carrot_navi_control(sm['carrotNavi'])
  return tracker.observe(sm, nav, enabled, sm.logMonoTime['carrotNavi'])


def warm():
  tracker = ExitPre()
  for i in (0, 1, 1, 1):
    assert push(tracker, sample(i)) == 250 and not tracker.distance
  return tracker


def test_only_a_lower_native_proposal_no_synthetic_turn():
  tracker, bus = warm(), sample(2)
  nav = bus['carrotNavi']
  assert push(tracker, bus) == 90 and tracker.distance == 790
  assert not nav.guidanceCurrent.meta.present
  guard = PreAdvisoryGuard()
  assert min(70, guard.admit('a', 108, push(tracker, bus))) == 70
  assert guard.admit('a', 108, push(tracker, sample(3, 70))) == 250
  assert guard.blocked and guard.admit('a', 108, push(tracker, sample(4))) == 250
  assert push(tracker, sample(5, 110)) == 250 and tracker.reason == 'not_lower'
  assert push(tracker, sample(6), False) == 250 and tracker.distance == 0


@pytest.mark.parametrize('field,value', [
  ('guidanceCurrent.meta.present', True), ('sessionId', 'b'), ('connected', False),
  ('navigationStatus.offRoute', True), ('navigationStatus.guidanceActive', False),
  ('navigationStatus.routePresent', False), ('route.meta.present', False), ('vehicle.virtualGps', True),
  ('vehicle.speedKph', 35.), ('laneCurrent.roadCategory', 3), ('guidanceNext.nearDirection', '其他路'),
  ('guidanceNext.turnType', 51), ('guidanceNext.distanceM', 690), ('route.remainingDistanceM', 4800),
  ('guidanceNext.meta.sequence', 2), ('guidanceNext.meta.receivedMonoTimeNanos', 9_000_000_000),
  ('speed.preAdjustValid', False), ('speed.preAdjustDeadlineMonoTimeNanos', 12_000_000_000),
  ('speed.meta.receivedMonoTimeNanos', 1), ('speed.roadLimitKph', 80), ('speed.preAdjustKph', 91),
])
def test_fail_closed(field, value):
  tracker, sm = warm(), sample(2)
  obj = sm['carrotNavi']
  for k in field.split('.')[:-1]:
    obj = getattr(obj, k)
  setattr(obj, field.split('.')[-1], value)
  assert push(tracker, sm) == 250


def test_stale_vehicle_or_park_clears_history():
  for field, val in [('canValid', False), ('canTimeout', True), ('gearShifter', 'park')]:
    t, sm = warm(), sample(2)
    setattr(sm['carState'], field, val)
    assert push(t, sm) == 250 and push(t, sample(3)) == 250
  sm = sample(2)
  sm.logMonoTime['carState'] -= 301_000_000
  assert push(warm(), sm) == 250


def test_service_next_exit_can_win_and_immediately_withdraw(monkeypatch):
  from openpilot.selfdrive.carrot import carrot_serv

  class Params:
    def __init__(self, *_args): pass
    def get(self, key):
      if key == 'PreSpeedGapPercent':
        return None
      return str({'AutoNaviSpeedCtrlMode': 1, 'AutoNaviSpeedSafetyFactor': 100}.get(key, 0))
    def get_int(self, key): return int(self.get(key))
    def get_float(self, key): return float(self.get(key))
    def get_bool(self, key): return bool(self.get_int(key))

  monkeypatch.setattr(carrot_serv, 'Params', Params)
  clock = [10_000_000_000]
  monkeypatch.setattr(carrot_serv.time, 'monotonic_ns', lambda: clock[0])
  serv = carrot_serv.CarrotServ()
  monkeypatch.setattr(serv, '_update_gps', lambda *_: 0.)
  monkeypatch.setattr(serv, 'update_nav_instruction', lambda _: None)
  monkeypatch.setattr(serv, 'update_auto_turn', lambda *_, **_kwargs: (250., 'none', 250., 0.))
  monkeypatch.setattr(serv, '_vehicle_navigation_display', lambda _: (False, 0, False))
  sent = {}
  pm = Obj(send=lambda name, message: sent.update({name: message}))
  for i in range(4):
    sm = sample(i)
    clock[0] = sm.logMonoTime['carrotNavi']
    sm["carState"].schoolZoneActive = False
    sm["carState"].gasPressed = False
    sm["carState"].brakePressed = False
    sm["carState"].vCruise = 115.
    if i == 3:
      sm['carrotNavi'].speed.preAdjustValid = False
    sm.alive.update(selfdriveState=True, navInstruction=False)
    sm.updated = {'carrotNavi': True}
    sm.update(selfdriveState=Obj(distanceTraveled=30.*i), modelV2=Obj(meta=Obj(modelTurnSpeed=16.)))
    serv.update_navi('', sm, pm, 250., [], [], 250., 'gpsLocationExternal')
    car = sent['carrotMan'].carrotMan
    assert (car.desiredSource, car.desiredSpeed) == (('pre', 108) if i == 2 else ('road', 110))
    assert not sm['carrotNavi'].guidanceCurrent.meta.present


def scheduled(policy, sm, enabled=True, tick_ms=0):
  nav = parse_carrot_navi_control(sm['carrotNavi'])
  now = sm.logMonoTime['carrotNavi'] + tick_ms * 1_000_000
  sm.logMonoTime['carState'] = now
  return policy.update(sm, nav, enabled, now)


@pytest.mark.parametrize('current', [True, False])
@pytest.mark.parametrize('distance', [800, 801])
def test_exit_boundary_and_ramp(current, distance):
  policy = ExitSchedule()
  speeds = []
  for i in range(10):
    sm = sample(i)
    msg = sm['carrotNavi']
    msg.guidanceNext.distanceM = distance + 60 - 30*i
    if current:
      msg.guidanceCurrent, msg.guidanceNext = msg.guidanceNext, msg.guidanceCurrent
    speeds.append(scheduled(policy, sm))
  start = 2 if distance == 800 else 3
  assert speeds == [250]*start + [max(90, 108-3*i) for i in range(10-start)]


@pytest.mark.parametrize('turn', [12, 13, 16, 19, 51, 1003])
def test_current_non_exit_vetoes_even_a_valid_next_exit(turn):
  from copy import deepcopy
  policy = ExitSchedule()
  for i in range(5):
    sm = sample(i)
    msg = sm['carrotNavi']
    msg.guidanceCurrent = deepcopy(msg.guidanceNext)
    msg.guidanceCurrent.turnType = turn
    assert scheduled(policy, sm) == 250


def test_gap_latch_uses_latest_vehicle_speed_between_navigation_messages():
  policy = ExitSchedule(percent=17)
  for i in range(3):
    sm = sample(i)
    scheduled(policy, sm)
  assert scheduled(policy, sm, tick_ms=50) == pytest.approx(107.85)
  sm['carState'].vEgo = 110/3.6
  assert scheduled(policy, sm, tick_ms=100) == 250
  assert policy.reason == 'gap_over_limit'
  assert scheduled(policy, sample(3)) == 250
  assert policy.reason == 'session_latched'


@pytest.mark.parametrize('field', ['master', 'limit', 'expired', 'off_route', 'cancel', 'speed36', 'stale'])
def test_withdrawal_ejects_active_ramp_immediately(field):
  policy = ExitSchedule()
  for i in range(4):
    value = scheduled(policy, sample(i))
  assert value == 105
  sm = sample(4)
  nav = sm['carrotNavi']
  if field == 'limit':
    nav.speed.roadLimitValid = False
  elif field == 'expired':
    nav.speed.preAdjustDeadlineMonoTimeNanos -= 10**9
  elif field == 'off_route':
    nav.navigationStatus.offRoute = True
  elif field == 'cancel':
    nav.navigationStatus.guidanceActive = False
  elif field == 'speed36':
    nav.speed.preAdjustKph = 36
  elif field == 'stale':
    nav.guidanceNext.meta.receivedMonoTimeNanos -= 2*10**9
  assert scheduled(policy, sm, enabled=field != 'master') == 250
  assert policy.value is None
