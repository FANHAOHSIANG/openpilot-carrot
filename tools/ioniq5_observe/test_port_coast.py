from openpilot.cereal import log
from openpilot.selfdrive.carrot.ioniq5.coast import CoastAudit
import pytest


def plan():
  m=log.LongitudinalPlan.new_message(aTarget=.8,allowThrottle=True)
  t=m.init('i5Trace')
  t.valid=t.engaged=t.modelValid=True
  t.speed,t.upper,t.gasProbability=9.,1.,.2
  return m


def test_hypothesis_only():
  m=plan()
  a=CoastAudit()
  initial=m.to_bytes()
  with log.LongitudinalPlan.from_bytes(initial) as p:
    r=a.observe_carrot(p,1000000000,True)
    assert r['hypothetical']==0 and p.allowThrottle and r['dec_active'] is None
    assert p.as_builder().to_bytes()==initial
  m.i5Trace.gasProbability=.65
  assert a.observe_carrot(m,1050000000,True)['hypothetical']==pytest.approx(.05)
  m.aTarget=-2.2
  m.shouldStop=True
  assert a.observe_carrot(m,1100000000,True)['hypothetical']==pytest.approx(-2.2)


@pytest.mark.parametrize('key',['modelValid','engaged','valid','forced','reset','override','enabled','gas','nan','clock'])
def test_deactivate(key):
  a,m=CoastAudit(),plan()
  assert a.observe_carrot(m,1000000000,True)['hypothetical']==0
  if key in ('valid','modelValid','engaged'): setattr(m.i5Trace,key,False)
  if key in ('reset','forced','override'): setattr(m.i5Trace,key,True)
  if key=='gas': m.i5Trace.gasProbability=-1
  if key=='nan': m.aTarget=float('nan')
  assert a.observe_carrot(m,1000000000 if key=='clock' else 1050000000,key!='enabled')['hypothetical'] is None
  assert a.previous is None
