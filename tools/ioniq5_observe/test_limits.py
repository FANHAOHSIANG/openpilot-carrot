from types import SimpleNamespace as NS
import pytest
from opendbc.car import structs, Bus
from opendbc.car.hyundai import carcontroller
from opendbc.car.hyundai.values import CAR, CarControllerParams, HyundaiFlags as F
from opendbc.car.hyundai.tests.test_steering_handover_controller import setup_controller, step
from limits import audit


def fixture():
  cp = NS(flags=F.CANFD | F.CAMERA_SCC | F.CANFD_HDA2,carFingerprint=CAR.HYUNDAI_IONIQ_5,
          steerControlType='torque',notCar=False,dashcamOnly=False)
  return cp, CarControllerParams(cp), dict(enabled=True, verified=True, fresh=True, active=True, fault=False,
                                         override=False, request=200, previous=0, driver=0., host=5)


@pytest.mark.parametrize('key', ['CANFD_HDA2','CAMERA_SCC','CANFD','ANGLE_CONTROL','control','fingerprint','dashcam','notCar'])
def test_configuration(key):
  cp,p,k = fixture()
  if key=='ANGLE_CONTROL': cp.flags |= F.ANGLE_CONTROL
  elif key=='control': cp.steerControlType='angle'
  elif key=='fingerprint': cp.carFingerprint=CAR.KIA_EV6
  elif key=='dashcam': cp.dashcamOnly=True
  elif key=='notCar': cp.notCar=True
  else: cp.flags &= ~getattr(F,key)
  assert audit(cp,p,**k)['reason']=='not_applicable'


@pytest.mark.parametrize('change', [dict(verified=False),dict(enabled=False),dict(fresh=False),dict(fault=True),
                                    dict(override=True),dict(active=False),dict(previous=300),dict(driver=float('nan'))])
def test_no_inference(change):
  cp,p,k = fixture()
  assert audit(cp,p,**(k|change))['candidate'] is None


@pytest.mark.parametrize('sign',[-1,1])
def test_manual_and_stricter(sign):
  cp,p,k = fixture()
  p.STEER_MAX, p.STEER_DELTA_UP = 330, 5
  k.update(request=sign*330,host=sign*5)
  assert audit(cp,p,**k)['candidate']==sign*2
  assert (p.STEER_MAX,p.STEER_DELTA_UP)==(330,5)
  k.update(previous=sign*269,host=sign*274)
  assert audit(cp,p,**k)['candidate']==sign*270
  p.STEER_MAX,p.STEER_DELTA_UP=200,1
  k.update(previous=0,host=sign)
  assert audit(cp,p,**k)['candidate']==sign
  k.update(previous=sign*199,host=sign*200)
  assert audit(cp,p,**k)['candidate']==sign*200


def host_trace(monkeypatch, enabled, custom=0):
  # Instantiate the actual B controller with a synthetic CP, in-memory CAN packing only.
  cp,_,k = fixture()
  _,cs,cc,settings = setup_controller(monkeypatch,angle=False,camera=True)
  params = structs.CarParams(carFingerprint=cp.carFingerprint, flags=int(cp.flags), steerControlType='torque',
                              wheelbase=3.,steerRatio=14.26)
  params.lateralTuning.init('torque')
  ctl = carcontroller.CarController({Bus.pt:'hyundai_canfd_generated'},params)
  cs.out.steeringPressed=False
  cs.out.steeringTorque=0
  settings.update(CustomSteerMax=custom,CustomSteerDeltaUp=4 if custom else 0)
  rows, observations=[],[]
  for i in range(240):
    cc.latActive = not 120<=i<130
    cc.actuators.torque = .9 if i<120 else -.9
    cs.out.steeringPressed = 95<=i<105
    cs.out.steeringTorque = -350 if cs.out.steeringPressed else 0
    previous = ctl.apply_torque_last
    out,msgs = step(ctl,cs,cc)
    rows.append((out.torqueOutputCan,float(out.torque),tuple((a,bytes(d),b) for a,d,b in msgs)))
    if enabled is not None:
      k.update(enabled=enabled, active=cc.latActive,override=cs.out.steeringPressed,previous=int(previous),
               request=round(cc.actuators.torque*ctl.params.STEER_MAX),host=int(out.torqueOutputCan),
               driver=float(cs.out.steeringTorque))
      observations.append(audit(params,ctl.params,**k))
  return rows, observations


@pytest.mark.parametrize('custom',[0,180,330])
def test_production_controller_triplet(monkeypatch,custom):
  b,_ = host_trace(monkeypatch,None,custom)
  on,ev = host_trace(monkeypatch,True,custom)
  off,_ = host_trace(monkeypatch,False,custom)
  assert b==on==off and any(x[0] for x in b)
  assert all(x[0]==0 for x in b[120:130])
  assert all(e['panda'] is None for e in ev)
  assert all(e['candidate'] is None for e in ev[95:105]+ev[120:130])
  assert any(e['candidate'] is not None for e in ev)
