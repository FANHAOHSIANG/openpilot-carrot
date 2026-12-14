import pytest
from coast import CoastAudit


def sunny():
  return dict(enabled=True,planner='sunnyRelease',dec=True,experimental=True,active=True,fresh=True,reset=False,
              speed=8.3,gas=.23,upper=1.,accel=.8,stop=False,mono=1.)


@pytest.mark.parametrize('planner',['sunnyRelease','sunnyVision'])
def test_cycles(planner):
  a = CoastAudit()
  for i, (p,expected) in enumerate(zip([.23,.45,.46,.88,.36,.12,.4],[0,.05,.1,.15,0,0,0], strict=True)):
    e = a.sample(**(sunny() | dict(planner=planner, gas=p, mono=1+i*.05)))
    assert e['candidate'] == pytest.approx(expected)
    assert not e['stop']


@pytest.mark.parametrize('key,value', [('planner','carrot'),('planner',None),('gas',None),('gas',1.01),('gas',float('nan')),
                                      ('enabled',False),('experimental',False),('dec',False),('active',False),('fresh',False),
                                      ('reset',True),('forced',True),('override',True),('stop',None),('mono',0)])
def test_unavailable(key,value):
  a = CoastAudit()
  assert a.sample(**(sunny() | {key:value}))['candidate'] is None
  assert a.previous is None


@pytest.mark.parametrize('speed', [0.,2.,2.5])
def test_launch(speed):
  assert CoastAudit().sample(**(sunny() | dict(speed=speed)))['candidate'] == .8


@pytest.mark.parametrize('stop', [True,False])
@pytest.mark.parametrize('gas', [0.,1.])
def test_lead_and_stop(stop,gas):
  a = CoastAudit()
  e = a.sample(**(sunny() | dict(accel=-2.,stop=stop,gas=gas)))
  assert e['candidate'] <= -2. and e['stop'] == stop
  if stop:
    assert a.sample(**(sunny() | dict(stop=True,gas=gas,mono=1.05)))['candidate'] <= 0


def test_duplicate_reset_and_fresh_pitch():
  a = CoastAudit()
  assert a.sample(**(sunny() | dict(pitch=0.,pose_age=.1)))['candidate'] == 0.
  assert a.sample(**sunny())['candidate'] is None
  assert a.sample(**(sunny() | dict(gas=1.,mono=1.05)))['candidate'] == .8
  for i in range(22):
    e = a.sample(**(sunny() | dict(pitch=0.,pose_age=.1,mono=1.1+i*.05)))
  assert e['candidate'] == pytest.approx(-.3)
  assert a.sample(**(sunny() | dict(reset=True,mono=2.2)))['candidate'] is None
