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


def blocked_approach():
  schedule = ExitSchedule()
  assert [scheduled(schedule, sample(i, 80)) for i in range(3)] == [250]*3
  assert schedule.reason == 'gap_over_limit' and schedule.guard.retry_count == 0
  return schedule


@pytest.mark.parametrize('current', [False, True])
def test_recheck_only_three_new_paired_exit_advisories(current):
  policy = blocked_approach()
  for i in (3, 4, 5):
    sm = sample(i)
    nav = sm['carrotNavi']
    if current:
      nav.guidanceCurrent, nav.guidanceNext = nav.guidanceNext, nav.guidanceCurrent
    if i == 5:
      assert scheduled(policy, sm) == 108
      assert policy.reason == 'exit_rate' and not policy.guard.blocked
      assert policy.guard.rejected_pair is None
      assert scheduled(policy, sm, tick_ms=50) == pytest.approx(107.85)
      break
    for ms in range(0, 600, 50):
      assert scheduled(policy, sm, tick_ms=ms) == 250
      assert policy.guard.retry_count == i-2 and policy.value is None


def test_next_to_current_sequence_handoff_reconfirms_without_permanent_block():
  policy = ExitSchedule()
  for i in range(3):
    sm = sample(i, 80)
    sm['carrotNavi'].guidanceNext.meta.sequence += 500
    assert scheduled(policy, sm) == 250
  assert policy.guard.blocked
  caps = []
  for i in range(3, 9):
    sm = sample(i)
    nav = sm['carrotNavi']
    nav.guidanceCurrent, nav.guidanceNext = nav.guidanceNext, nav.guidanceCurrent
    caps.append(scheduled(policy, sm))
  # First discard the discontinuity and confirm the approach again.
  assert caps == [250]*5+[108]


@pytest.mark.parametrize('stuck', ['cue', 'policy', 'timestamp', 'deadline'])
def test_one_advancing_channel_cannot_release_exit(stuck):
  policy = blocked_approach()
  sm = sample(3)
  sm['carrotNavi'].speed.preAdjustDeadlineMonoTimeNanos += 500_000_000
  assert scheduled(policy, sm) == 250 and policy.guard.retry_count == 1
  nav = sm['carrotNavi']
  if stuck == 'cue':
    # A fresh speed arrives between successive route observations.
    nav.speed.meta.sequence += 1
    nav.speed.meta.sourceTimestampMillis += 100
    nav.speed.meta.receivedMonoTimeNanos += 100_000_000
    nav.speed.preAdjustDeadlineMonoTimeNanos += 100_000_000
    ms = 100
  else:
    sm, ms = sample(4), 0
    speed = sm['carrotNavi'].speed
    if stuck == 'policy':
      speed.meta.sequence -= 1
    elif stuck == 'timestamp':
      speed.meta.sourceTimestampMillis -= 1000
    else:
      speed.preAdjustDeadlineMonoTimeNanos = nav.speed.preAdjustDeadlineMonoTimeNanos
  assert scheduled(policy, sm, tick_ms=ms) == 250
  assert policy.guard.retry_count == 1


@pytest.mark.parametrize('fault', ['over', 'expired', 'withdrawn', 'not_lower', 'no_limit', 'disabled'])
def test_new_failure_restarts_consecutive_exit_votes(fault):
  policy = blocked_approach()
  for i in (3, 4):
    assert scheduled(policy, sample(i)) == 250
  assert policy.guard.retry_count == 2
  sm = sample(5, {'over': 80, 'not_lower': 110}.get(fault, 90))
  speed = sm['carrotNavi'].speed
  if fault == 'expired':
    speed.preAdjustDeadlineMonoTimeNanos -= 10**9
  elif fault == 'withdrawn':
    speed.preAdjustValid = False
  elif fault == 'no_limit':
    speed.roadLimitValid = False
  assert scheduled(policy, sm, enabled=fault != 'disabled') == 250
  assert policy.guard.blocked and policy.guard.retry_count == 0
  n = 5 if fault == 'disabled' else 3
  assert [scheduled(policy, sample(i)) for i in range(6, 6+n)] == [250]*(n-1)+[108]


@pytest.mark.parametrize('fault', ['through', 'fork', 'cancel', 'off_route', 'no_route', 'no_cue', 'unmatched', 'past'])
def test_only_the_guided_exit_can_retry(fault):
  from copy import deepcopy
  policy = blocked_approach()
  for i in (3, 4):
    assert scheduled(policy, sample(i)) == 250
  assert policy.guard.retry_count == 2
  for i in (5, 6, 7, 8):
    sm = sample(i)
    nav = sm['carrotNavi']
    if fault in ('through', 'fork'):
      nav.guidanceCurrent = deepcopy(nav.guidanceNext)  # A real exit is still listed after it.
      nav.guidanceCurrent.turnType = 51 if fault == 'through' else 1003
    elif fault == 'cancel':
      nav.navigationStatus.guidanceActive = False
    elif fault == 'off_route':
      nav.navigationStatus.offRoute = True
    elif fault == 'no_route':
      nav.navigationStatus.routePresent = False
    elif fault == 'no_cue':
      nav.guidanceNext.meta.present = False
    elif fault == 'unmatched':
      nav.guidanceNext.nearDirection = '其他出口'
    else:
      nav.guidanceNext.distanceM = 0
    assert scheduled(policy, sm) == 250 and policy.guard.retry_count == 0
    assert not policy.tracker.distance and policy.value is None
  # Reacquire the exit first. A gap in guidance discarded the two earlier votes.
  assert [scheduled(policy, sample(i)) for i in range(9, 14)] == [250]*4+[108]


@pytest.mark.parametrize('same_name', [True, False])
def test_independent_next_exit_same_connection(same_name):
  policy = blocked_approach()
  assert scheduled(policy, sample(3)) == 250 and policy.guard.retry_count == 1
  assert scheduled(policy, sample(4), enabled=False) == 250
  caps = []
  for i in (40, 41, 42):
    sm = sample(i)
    cue = sm['carrotNavi'].guidanceNext
    cue.distanceM = 750-(i-40)*30
    if not same_name:
      cue.nearDirection = cue.roadName = cue.mainText = '西交流道'
    caps.append(scheduled(policy, sm))
  assert caps == [250, 250, 108]  # Only the new exit's own approach checks.
  assert policy.guard.rejected_pair is None
