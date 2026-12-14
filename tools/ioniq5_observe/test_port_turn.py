from types import SimpleNamespace as NS
import pytest
from openpilot.cereal import log, car
from openpilot.selfdrive.modeld.action_identity import stamp_identity, artifact_key
from openpilot.selfdrive.carrot.ioniq5.turn import TurnAudit, observe_turn
from openpilot.selfdrive.controls.tests.test_curve_centering_controls import drive
from openpilot.selfdrive.controls.tests.test_controlsd_publish import publish_fixture


@pytest.mark.parametrize('runner,source',[
  (NS(usbgpu=False,observer_key='small'),'internal'),
  (NS(usbgpu=True,pkl_path='a'*64+'/model.pkl'),'usbGpu'),
  (NS(usbgpu=True,pkl_path='a'*64+'/model.pkl',held_output=True),'unknown'),
  (NS(active=True,spec=NS(sha256='a'*64),small=NS()),'jetlink'),
  (NS(active=False,small=NS(usbgpu=False,observer_key='small')),'internal'),
  (NS(usbgpu=True,observer_key='lat2v'),'unknown'),
  (NS(usbgpu=True),'unknown'),(NS(),'unknown')])
def test_wire_provenance(runner,source):
  m=log.ModelDataV2.new_message()
  stamp_identity(m,runner)
  with log.ModelDataV2.from_bytes(m.to_bytes()) as r:
    assert r.actionModelSource==source
    assert bool(r.actionModelId) == (source!='unknown')


def test_key():
  assert not artifact_key(None, True)
  assert artifact_key('/tmp/driving_tinygrad.pkl',False)=='driving_tinygrad'
  assert artifact_key('private-id-elsewhere/model.pkl',True)==''
  assert artifact_key('big_driving_abcdef0123456789_tinygrad.pkl',True)=='abcdef0123456789'


def test_controls_evidence(drive):
  ctl,tick=drive
  ctl.hkg_phase1_enabled=True
  tick()
  assert ctl._i5_filter is not None
  pub,sent,publish=publish_fixture('hyundai',0,True)
  pub._i5_filter=ctl._i5_filter
  publish()
  observed=sent['controlsState'].controlsState
  assert observed.i5ModelFilter
  assert observed.i5Previous==pytest.approx(ctl._i5_filter[0])
  ctl.hkg_phase1_enabled=False
  tick()
  assert ctl._i5_filter is None


@pytest.mark.parametrize('failure',['none','unaligned','limited','off','source','mismatch','driver','old','lane'])
def test_typed_inputs(failure):
  a=TurnAudit()
  m=log.ModelDataV2.new_message(actionModelId='small',actionModelSource='internal')
  m.action.desiredCurvature=.05
  m.orientationRate.z=[.25]*33
  m.velocity.x=[5.]*33
  m.meta.desire='turnRight'
  cs=car.CarState.new_message(vEgo=5.,gearShifter='drive',canValid=True)
  c=log.ControlsState.new_message(i5Previous=.044,i5ModelFilter=True)
  for i in range(5):
    stamp=10000000000+i*50000000
    c.lateralPlanMonoTime=stamp
    m.timestampEof=stamp-40000000
    m.frameId=i
    x=observe_turn(a,m.as_reader(),cs.as_reader(),c.as_reader(),stamp,stamp,True)
    c.desiredCurvature=x['clipped_base']
    if i==4:
      if failure=='unaligned': c.lateralPlanMonoTime-=1
      if failure=='limited': c.i5CurvatureLimited=True
      if failure=='source': m.actionModelSource='jetlink'
      if failure=='mismatch': c.desiredCurvature=.09
      if failure=='driver': cs.steeringPressed=True
      if failure=='old': m.timestampEof=0
      if failure=='lane': c.activeLaneLine=True
    r=observe_turn(a,m.as_reader(),cs.as_reader(),c.as_reader(),stamp,stamp+30000000,failure!='off')
  assert r['eligible'] == (failure=='none')
  if r['eligible']:
    assert r['clipped_candidate']>r['clipped_base']
