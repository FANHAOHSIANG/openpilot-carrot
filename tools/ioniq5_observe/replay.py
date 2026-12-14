"""Deterministic synthetic replay in the desktop test environment. No sockets or log reader."""
from collections import Counter
from pathlib import Path
import hashlib
import json
import math
import sys
import numpy as np
import pytest

from turn import TurnAudit
from curve import CurveAudit
from coast import CoastAudit
from test_turn import scene
from test_curve import inputs
from test_coast import sunny
from test_limits import host_trace
from openpilot.selfdrive.controls.tests.test_curve_centering_controls import drive
from openpilot.selfdrive.controls.tests.test_curve_centering import curve_model
from openpilot.selfdrive.controls.lib.curve_centering import CurveCentering
from openpilot.selfdrive.carrot.curve_speed import curve_speed
from types import SimpleNamespace as NS


def stats(a):
  return dict(n=len(a), median=float(np.median(a)), p95=float(np.percentile(a,95)), worst=float(max(a))) if a else None


def turn_trace(speed,sign):
  m,c,k = scene(sign,speed)
  a = TurnAudit()
  prev = 0.
  rows = []
  for i in range(300):
    m.frameId = i // 5
    t = m.frameId*.05
    target = sign*.055*(.5-.5*math.cos(math.pi*min(t,1.,max(0.,2.5-t))))
    m.action.desiredCurvature = target
    m.orientationRate.z = [target*speed]*33
    r = a.sample(m,c,stamp=1+(i//5)*50/1000,now=1+i*10/1000,**(k|dict(prev=prev,delta=0.)))
    if r["clipped_base"] is None: raise ValueError((i,r,prev, type(prev)))
    prev = float(r["clipped_base"])
    rows.append(r)
  out = dict(speed=speed,side='R' if sign>0 else 'L', reasons=dict(Counter(x['reason'] for x in rows)))
  for name in ('clipped_base','clipped_candidate'):
    vals = [r[name]*sign for r in rows]
    out[name] = dict(entry_error=stats([abs(vals[i]-rows[i]['raw']*sign) for i in range(100)]),
                     half_target_ms=next((i*10 for i,x in enumerate(vals) if x>=.0275),None),
                     entry_overshoot=max([0.]+[vals[i]-sign*rows[i]['raw'] for i in range(100)]),
                     reversals=sum(x*y<0 for x,y in zip(vals,vals[1:])))
  out['clipped_diff']=stats([abs(x['clipped_base']-x['clipped_candidate']) for x in rows])
  return out


def curvature():
  a = CurveAudit()
  m,c,k = inputs()
  k.update(cruise=25.,carrot=25.)
  events = []
  for i in range(260):
    m.frameId=i
    m.orientationRate.z=[.3 if i<60 else 0.]*33
    events.append(a.sample(m,c,mono=10+i*.05,**k))
  caps = [e['acc_reference'] for e in events]
  slope = np.diff(caps)/.05
  first = next(i for i,v in enumerate(caps) if v<25)
  end = next(i for i in range(60,len(caps)) if caps[i]>=25)
  return dict(n=len(caps),first_ms=first*50,recovery_ms=(end-60)*50,distance=None,
              max_cap_drop_mps2=round(float(-min(slope)),5),max_cap_slope_change_mps3=round(float(max(abs(np.diff(slope)))/.05),5),
              actual_accel=None,actual_jerk=None,states=dict(Counter(e['reason'] for e in events)))


def highway():
  # Evaluate geometry against known synthetic lane centers, not driven trajectory.
  curves = []
  for sign in (-1, 1):
    for v15 in (False, True):
      for offset in (-.3, 0., .1, .25, .4):
        m = curve_model(curvature=sign*.0018, inward=offset)
        cc = CurveCentering()
        x = m.position.x
        gaps = [abs(y-.5*(l+r)) for xx,y,l,r in zip(x,m.position.y,m.laneLines[1].y,m.laneLines[2].y,strict=True) if 5<=xx<=25]
        steps = []
        for i in range(40):
          m.frameId = i+1
          steps.append(cc.update(m,25.,gentle_bend_test=v15))
        curves.append(dict(side=sign,v15=v15,offset_m=offset,abs_model_lane_gap_m=stats(gaps),
                           correction_1pm=steps[-1],active=sum(x!=0 for x in steps)))
  return curves


def fixed_fixture():
  f = Path('openpilot/selfdrive/carrot/tests/fixtures/curve_speed_models.json')
  out = {}
  for label,v in json.loads(f.read_text()).items():
    m = NS(**{name:NS(**data) for name,data in v.pop('model').items()})
    r = curve_speed(m,**v)
    out[label] = dict(curve_kph=float(r.curve_kph),approach_kph=float(r.approach_kph))
  return out


def fixed_controls(enabled):
  rows,diagnostics=[],Counter()
  with pytest.MonkeyPatch.context() as mp:
    control,tick = drive.__wrapped__(mp)
    control.hkg_phase1_enabled=True
    sm=control.sm
    c,m=sm['carState'],sm['modelV2']
    observer=TurnAudit()
    for i in range(300):
      c.vEgo=c.vEgoRaw=5. if i<150 else 15.
      c.steeringPressed=75<=i<85
      c.steerFaultTemporary=220<=i<225
      if i<150:
        m.action.desiredCurvature=.04 if i<80 else -.04
      else:
        m.action.desiredCurvature=.004
      prev=control.desired_curvature
      cc=tick(camera=(i%5==0),elapsed_ms=10)
      if enabled is not None:
        obs=observer.sample(m,c,enabled=enabled,hkg=True,model_mode=True,valid=True,
                            lat_active=cc.latActive,limited=False,prev=prev,delta=control.curve_centering_delta,
                            stamp=sm.recv_time['modelV2'],now=sm.logMonoTime['carState']*1e-9,roll=0.)
        diagnostics[obs['reason']]+=1
      rows.append((cc.latActive,cc.longActive,cc.actuators.curvature,cc.actuators.torque,cc.actuators.accel,
                   control.curve_centering_delta))
  assert any(r[2] for r in rows)
  return rows,dict(diagnostics)


def triplets():
  modes = (None,True,False)
  results={}
  for custom in (None,0,180,330):
    traces=[]
    for enabled in modes:
      if custom is None:
        rows,events=fixed_controls(enabled)
        if enabled: results['B_model_status']=events
      else:
        with pytest.MonkeyPatch.context() as mp:
          rows,events=host_trace(mp,enabled,custom)
          if enabled:
            results['limits_%d'%custom] = dict(first=events[0],last=events[-1],counts=dict(Counter(e['reason'] for e in events)))
      traces.append(rows)
    if custom is None:
      results['takeover']=[dict(tick=i,lat=bool(rows[i][0]),target=float(rows[i][2]),torque=float(rows[i][3]))
                           for i in (74,75,84,85,219,220,224,225)]
    key='controls' if custom is None else 'host_%d'%custom
    results[key]=dict(frames=len(rows),diff=sum(not (a==b==c) for a,b,c in zip(*traces,strict=True)),
                      digests=[hashlib.sha256(repr(x).encode()).hexdigest() for x in traces])
  return results


def main(directory):
  dest=Path(directory)
  dest.mkdir(parents=True,exist_ok=True)
  turns=[turn_trace(v,s) for v in (3.,5.,6.,7.5) for s in (-1,1)]
  a=CoastAudit()
  dec=[a.sample(**(sunny()|dict(mono=1+i*.05,gas=p))) for i,p in enumerate([.23,.45,.46,.88,.36,.12,.4])]
  result=dict(turn=turns,curve=curvature(),dec=dec,replay=triplets(),B_geometry=fixed_fixture(),highway=highway())
  summary=dict(format='i5.synthetic.v1',turn=sum(x['reasons'].get('shadow',0) for x in turns),total=2400,
               ms=result['curve']['first_ms'],veto=sum(e['reason']=='veto' for e in dec),
               diff=sum(e.get('diff',0) for e in result['replay'].values() if isinstance(e,dict)),addedStops=sum(e['stop'] for e in dec))
  for name,data in [('metrics',result),('summary',summary)]:
    (dest/(name+'.json')).write_text(json.dumps(data,indent=2,allow_nan=False)+'\n')
  print(summary)
  assert not summary['diff'] and not summary['addedStops']


if __name__=='__main__':
  main(sys.argv[1])
