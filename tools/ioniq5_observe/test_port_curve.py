from types import SimpleNamespace as NS
import pytest
from openpilot.cereal import log, custom, car
from openpilot.selfdrive.carrot.ioniq5.plan_trace import publish_trace
from openpilot.selfdrive.carrot.ioniq5.curve import observe_curve


def trace():
  import time
  class SM(dict):
    recv_time={'modelV2':time.monotonic()}
    logMonoTime={'carrotMan':900000000}
    seen=valid=alive={'carrotMan':True}
    def all_checks(self,_): return True
  sm=SM(carState=car.CarState.new_message(vEgo=20.,gearShifter='drive',canValid=True),
        modelV2=log.ModelDataV2.new_message(),carControl=car.CarControl.new_message(longActive=True),
        selfdriveState=log.SelfdriveState.new_message(enabled=True))
  sm['modelV2'].meta.disengagePredictions.gasPressProbs=[0.,.22]
  p=NS(_i5_inputs=(30.,False,False,1.1),hkg_phase1_enabled=True,mpc=NS(mode='acc'),
       CP=NS(openpilotLongitudinalControl=True),hkg_curve_ceiling=18.,hkg_curve=NS(reason='curve'))
  msg=log.LongitudinalPlan.new_message(aTarget=.7, vTargetNow=19.,modelMonoTime=960000000)
  publish_trace(msg,p,sm,NS(v_cruise=23.))
  return msg


@pytest.mark.parametrize('case,expected',[('normal','lower_reference'),('low','other_constraint'),
   ('tie','tie'),('lead','other_constraint'),('stop','other_constraint'),('reset','inactive'),('forced','inactive'),
   ('blended','inactive'),('disabled','inactive'),('invalid',None)])
def test_selection(case,expected):
  m=trace()
  t=m.i5Trace
  if case=='low': t.carrot=16
  if case=='tie': t.carrot=18
  if case=='lead': m.longitudinalPlanSource='lead0'
  if case=='stop': m.shouldStop=True
  if case=='reset': t.reset=True
  if case=='forced': t.forced=True
  if case=='blended': t.accMode=False
  if case=='disabled': t.hkg=False
  if case=='invalid': t.cruise=float('nan')
  with log.LongitudinalPlan.from_bytes(m.to_bytes()) as plan:
    r=observe_curve(plan,1000000000)
    assert r.get('status')==expected
    if expected:
      assert r['target_now']==19. and r['nav'] is None
    if expected=='inactive': assert r['ceiling'] is None


@pytest.mark.parametrize('age,fresh',[(0,True),(250,True),(251,False),(-1,False)])
def test_nav(age,fresh):
  m=trace()
  nav=custom.CarrotMan.new_message(desiredSource='Route',desiredSpeed=64,vTurnSpeed=-76,
                                  szPosRoadName='private pre_raw=63.9 pre_gate=inactive')
  r=observe_curve(m,900000000+age*1000000,nav=nav.as_reader())
  assert (r['nav'],r['vturn_kph'],r['pre_raw_kph']) == (('route',76,63.9) if fresh else (None,None,None))
  assert 'private' not in repr(r)


def test_legacy():
  m=log.LongitudinalPlan.new_message()
  publish_trace(m,None,None,None)
  assert observe_curve(m,1000000000)=={'reason':'no_trace'}
