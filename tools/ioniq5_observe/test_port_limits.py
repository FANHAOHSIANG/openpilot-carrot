import json
import pytest
from opendbc.car import structs, Bus
from opendbc.car.hyundai import carcontroller
from opendbc.car.hyundai.values import CAR, HyundaiFlags as F
from opendbc.car.hyundai.steering_observations import STATUS_KEY, PROFILE_KEY
from opendbc.car.hyundai.tests.test_steering_handover_controller import setup_controller, step
from opendbc.car.hyundai.tests.test_steering_observations import Memory
from openpilot.selfdrive.carrot.ioniq5.limits import observe_snapshot


def simulate(mp,on):
  _,cs,cc,settings=setup_controller(mp,angle=False,camera=True)
  flags=F.CANFD | F.CAMERA_SCC | F.CANFD_HDA2
  cp=structs.CarParams(brand='hyundai',carFingerprint=CAR.HYUNDAI_IONIQ_5,flags=int(flags),steerControlType='torque',
                        wheelbase=3.,steerRatio=14.26)
  cp.lateralTuning.init('torque')
  disk,ram=Memory(),Memory()
  settings['CustomSteerMax']=330
  disk.get_int=lambda key: settings.get(key,0)
  disk.get_bool=lambda key: on and key=='LowSpeedSteerObserveOnly'
  mp.setattr(carcontroller,'Params',lambda *args: ram if args else disk)
  ctl=carcontroller.CarController({Bus.pt:'hyundai_canfd_generated'},cp)
  cs.out.steeringPressed=False
  cs.out.vEgo=cs.out.vEgoRaw=5.
  cs.out.steeringTorque=0.
  cs.out.gearShifter='drive'
  values=[]
  for i in range(111):
    cc.actuators.torque=.5 if i<100 else -.25
    a,msgs=step(ctl,cs,cc)
    values.append((a.torqueOutputCan,[(n,bytes(d),b) for n,d,b in msgs]))
  return cp,values,disk,ram


@pytest.fixture(scope='module')
def snapshot():
  with pytest.MonkeyPatch.context() as mp:
    cp,out,disk,ram=simulate(mp,True)
  with pytest.MonkeyPatch.context() as mp:
    _,original,_,empty=simulate(mp,False)
  assert original==out and STATUS_KEY not in empty
  assert 'previous' not in disk[PROFILE_KEY] and 'driver' not in disk[PROFILE_KEY]
  return cp,ram[STATUS_KEY]


def test_status(snapshot):
  cp,raw=snapshot
  result=observe_snapshot(cp,raw,1.15,True)
  assert result['reason'] in ('same','bounded','retain_host') and result['panda'] is None
  assert abs(result['candidate'])<=abs(result['host'])


@pytest.mark.parametrize('key',['future','off','unknown','stale','previous','usable','invalid','flags','nan'])
def test_invalid(snapshot,key):
  cp,raw=snapshot
  cp=cp.as_reader().as_builder()
  x=json.loads(raw)
  if key=='future': x['monotonic']=2
  if key=='previous': x['current']['previous']=None
  if key=='usable': x['current']['usable']=False
  if key=='flags': cp.flags=0
  if key=='unknown': cp=None
  if key=='nan': x['current']['driver']=float('nan')
  raw='bad' if key=='invalid' else json.dumps(x)
  assert observe_snapshot(cp,raw,4 if key=='stale' else 1.15,key!='off').get('candidate') is None
