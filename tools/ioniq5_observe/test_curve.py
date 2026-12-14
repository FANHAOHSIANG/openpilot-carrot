from types import SimpleNamespace as NS
import math
import pytest
from curve import CurveAudit
from openpilot.selfdrive.modeld.constants import ModelConstants
from openpilot.selfdrive.controls.tests.test_hkg_test_scoped import production_method
from openpilot.selfdrive.controls.lib.hkg_phase1 import CurveSpeedEnvelope


def inputs():
  x = [25*t for t in ModelConstants.T_IDXS]
  model = NS(frameId=0, position=NS(x=x,y=[0.]*33,z=[0.]*33), velocity=NS(x=[25.]*33), orientationRate=NS(z=[.3]*33))
  cs = NS(vEgo=25., canValid=True, canTimeout=False, steerFaultTemporary=False, steerFaultPermanent=False,
          gasPressed=False, brakePressed=False, steeringPressed=False, gearShifter='drive', standstill=False)
  opts = dict(cruise=30., carrot=30., hkg=True, active=True, fresh=True, reset=False, forced=False, mode='acc')
  return model, cs, opts


@pytest.mark.parametrize('update,expected', [
  ({},'unverified'), (dict(carrot=10.),'other_constraint'), (dict(stop=True),'other_constraint'),
  (dict(lead=True,source='lead0'),'other_constraint'), (dict(carrot=24.94),'tie'),
  (dict(source='cruise',stop=False,final=24.94),'binding'),
  (dict(source='cruise',stop=False,final=16.),'other_constraint'), (dict(source='cruise',final=24.94),'unverified'),
  (dict(source='cruise',stop=False,final=26.),'unverified')])
def test_provenance(update,expected):
  a = CurveAudit()
  m,c,k = inputs()
  for i in range(3):
    m.frameId = i
    e = a.sample(m,c,mono=1+i*.05, **(k|update))
    if i < 2:
      assert e['ceiling'] is None
  assert e['status'] == expected
  assert e['pre'] is None and e['vturn'] is None
  assert e['ceiling'] == pytest.approx(24.94)


@pytest.mark.parametrize('fault', [dict(reset=True),dict(forced=True),dict(fresh=False),dict(mode='blended'),
                                   dict(hkg=False),dict(active=False),dict(dt=.2),dict(cruise=math.nan)])
def test_revoke(fault):
  a = CurveAudit()
  m,c,k = inputs()
  for i in range(5):
    m.frameId = i
    e = a.sample(m,c,mono=1+i*.05, **(k | (fault if i==3 else {})))
    assert (e['ceiling'] is not None) == (i==2)


def test_against_production_method():
  now = 0.
  fn = production_method('openpilot/selfdrive/controls/lib/longitudinal_planner.py','LongitudinalPlanner',
                         'update_hkg_curve_speed',dict(time=NS(monotonic=lambda:now)))
  m,c,k = inputs()
  class SM(dict):
    recv_time = {}
    def all_checks(self,services): return True
  sm = SM(carState=c,modelV2=m,carControl=NS(latActive=True,longActive=True),selfdriveState=NS(enabled=True))
  planner = NS(CP=NS(openpilotLongitudinalControl=True),mpc=NS(mode='acc'),hkg_curve=CurveSpeedEnvelope(),
               dt=.05,hkg_phase1_enabled=True)
  audit = CurveAudit()
  for i in range(500):
    m.frameId = i
    m.orientationRate.z = [.3 if i%150 < 65 else 0.]*33
    now = 1+i*.05
    sm.recv_time['modelV2'] = now
    k.update(forced=i==170, reset=i==205)
    fn(planner,sm,k['cruise'],k['forced'] or k['reset'])
    assert audit.sample(m,c,mono=now,**k)['ceiling'] == planner.hkg_curve_ceiling
