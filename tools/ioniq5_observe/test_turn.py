from types import SimpleNamespace as NS
import pytest
from turn import TurnAudit


def scene(sign=1, speed=5.):
  cs = NS(vEgo=speed, standstill=False, gearShifter='drive', steerFaultTemporary=False, steerFaultPermanent=False,
          brakePressed=False, steeringPressed=False, gasPressed=False, leftBlinker=False, rightBlinker=False,
          canValid=True, canTimeout=False)
  m = NS(frameId=1, action=NS(desiredCurvature=sign*.05), actionModelSource='internal', actionModelId='small',
         meta=NS(laneChangeState='off', desire='turnRight' if sign > 0 else 'turnLeft'),
         orientationRate=NS(z=[sign*.05*speed]*33), velocity=NS(x=[speed]*33))
  return m, cs, dict(enabled=True, hkg=True, model_mode=True, valid=True, lat_active=True, limited=False,
                     prev=sign*.044, delta=sign*.0001, roll=0.)


def drive(observer, scene, frame, age=.03, **override):
  m, cs, kwargs = scene
  m.frameId = frame
  stamp = 10 + frame*.05
  observer.sample(m, cs, stamp=stamp, now=stamp, **(kwargs | override))
  return observer.sample(m, cs, stamp=stamp, now=stamp+age, **(kwargs | override))


@pytest.mark.parametrize("sign", [-1, 1])
def test_sustained(sign):
  a, s = TurnAudit(), scene(sign)
  r = [drive(a, s, i) for i in (1, 1, 2, 3, 4)]
  assert [x['eligible'] for x in r] == [False]*3 + [True]*2
  assert r[-1]['centered'] == pytest.approx(sign*.0501)
  assert sign*r[-1]['baseline'] < sign*r[-1]['candidate'] < .0501
  assert abs(r[-1]['clipped_candidate'] - s[2]['prev']) <= .0020001
  assert not drive(a, s, 6)['eligible']


@pytest.mark.parametrize("v", [5/3.6, 30/3.6, 32., 0.])
def test_edges(v):
  a, s = TurnAudit(), scene(speed=v)
  assert not any(drive(a, s, i)['eligible'] for i in range(5))


@pytest.mark.parametrize("fault", ['disabled','source','no_id','jetlink','lat2v','stale','wrong','driver','brake','gas',
                                    'fault','missing','nan','limited','lane','reverse','change','blink','empty','identity'])
def test_drop(fault):
  a, s = TurnAudit(), scene()
  m, c, k = s
  assert drive(a, s, 1)['eligible'] is False
  for i in (2, 3, 4):
    r = drive(a, s, i)
  assert r['eligible']
  if fault == 'source': del m.actionModelSource
  if fault == 'no_id': del m.actionModelId
  if fault == 'identity': m.actionModelId = 'replacement'
  if fault == 'empty': m.actionModelId = ''
  if fault == 'jetlink': m.actionModelSource = 'JetLink'
  if fault == 'lat2v': m.actionModelId = 'lat2v'
  if fault == 'wrong': m.meta.desire = 'turnLeft'
  if fault == 'reverse': m.orientationRate.z[7] *= -1
  if fault == 'missing': m.velocity.x = []
  if fault == 'nan': m.velocity.x[9] = float('nan')
  if fault == 'driver': c.steeringPressed = True
  if fault == 'brake': c.brakePressed = True
  if fault == 'gas': c.gasPressed = True
  if fault == 'fault': c.steerFaultTemporary = True
  if fault == 'lane': k['model_mode'] = False
  if fault == 'disabled': k['enabled'] = False
  if fault == 'limited': k['limited'] = True
  if fault == 'change': m.meta.laneChangeState = 'laneChangeStarting'
  if fault == 'blink': c.leftBlinker = True
  v = drive(a, s, 5, .2 if fault == 'stale' else .03)
  assert not v['eligible'] and v['candidate'] == v['baseline']
  assert not drive(a, scene(), 6)['eligible']
