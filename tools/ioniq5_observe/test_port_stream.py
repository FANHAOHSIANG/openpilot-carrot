"""Loopback websocket and real serialized sensor messages, no vehicle IPC."""
import asyncio
import json
import time

import pytest
from aiohttp import web, WSMsgType, WSServerHandshakeError
from aiohttp.test_utils import TestServer, TestClient
from openpilot.cereal import log
from openpilot.selfdrive.carrot.ioniq5 import stream, observer


class Messages(dict):
  def __init__(self):
    super().__init__()
    self.updated=dict.fromkeys(observer.SERVICES,False)
    self.valid,self.alive=self.updated.copy(),self.updated.copy()
    self.logMonoTime=dict.fromkeys(observer.SERVICES,0)

  def add(self, k, t, **values):
    m=log.Event.new_message(logMonoTime=t,valid=True)
    m.init(k).from_dict(values)
    with log.Event.from_bytes(m.to_bytes()) as event:
      self[k]=getattr(event,k)
      self.logMonoTime[k]=event.logMonoTime
      self.updated[k]=self.valid[k]=self.alive[k]=True


def sample(t,delta=0):
  sm=Messages()
  sm.add('carState',t,canValid=True,vEgo=6.,gearShifter='drive')
  sm.add('controlsState',t,lateralPlanMonoTime=t-2,desiredCurvature=.02)
  sm.add('modelV2',t-2,frameId=108,timestampEof=t-20000000,actionModelId='not-exported',actionModelSource='internal')
  sm.add('carrotMan',t-3,desiredSource='Route',vTurnSpeed=-50,szPosRoadName='secret pre_raw=43.0 pre_gate=inactive')
  sm.add('longitudinalPlan',t-1,modelMonoTime=t-2,aTarget=.8,vTargetNow=16.,
         i5Trace=dict(valid=True,modelValid=True,engaged=True,accMode=True,hkg=True,cruise=20.,carrot=19.,
                      ceiling=15.,speed=6.,gasProbability=.15,upper=1.,reason='curve',carrotMonoTime=t-3-delta))
  return sm


@pytest.mark.parametrize('turn,dec',[(True,True),(True,False),(False,True),(False,False)])
def test_reader(turn,dec):
  r=observer.Reader(turn,dec)
  t=10**10
  sm=sample(t)
  result=r.sample(sm,t)
  assert result['curve']['pre_raw_kph']==43
  assert result['curve']['status']=='lower_reference'
  assert result['dec'].get('hypothetical')==(0 if dec else None)
  assert result['turn']['reason']==('not_hkg_model' if turn else 'disabled')
  assert 'secret' not in repr(result) and 'not-exported' not in repr(result)
  assert r.sample(sm,t) is None


def test_join_identity_and_recovery():
  t=10**10
  r=observer.Reader(True,True)
  assert r.sample(sample(t,1),t)['curve']['nav'] is None
  assert r.sample(sample(t+10000000),t+10000000)['dec']['reason']=='clock'
  assert r.sample(sample(t),t) is None
  assert r.sample(sample(t),t)['dec']['reason']=='veto'


@pytest.mark.parametrize('key',['controlsState','carState','can','plan','old','future'])
def test_stale(key):
  t=10**10
  sm=sample(t)
  if key in sm: sm.valid[key]=False
  if key=='old': sm.logMonoTime['controlsState']-=110000000
  if key=='future': sm.logMonoTime['carState']+=1000000
  if key=='plan': sm.valid['longitudinalPlan']=False
  if key=='can': sm.add('carState',t,canValid=False)
  out=observer.Reader(True,True).sample(sm,t)
  if key=='plan':
    assert out['curve']==out['dec']=={'reason':'stale'}
  else:
    assert out is None


def test_loopback(monkeypatch):
  # Exercise the production worker including the subscription loop, using a fake subscriber.
  from openpilot.cereal import messaging
  from openpilot.common import params
  state=[]
  class Sub(Messages):
    def __init__(self,keys,poll):
      assert keys==list(observer.SERVICES) and poll=='controlsState'
      state.append('opened')
      super().__init__()
    def update(self,timeout):
      time.sleep(.05)
      sm=sample(time.monotonic_ns())
      self.update_data(sm)
    def update_data(self,sm):
      self.__dict__.update(sm.__dict__)
      dict.update(self,sm)
  class ReadOnly:
    def __init__(self,*a): pass
    def get_bool(self,k): return False
  monkeypatch.setattr(messaging,'SubMaster',Sub,raising=False)
  monkeypatch.setattr(params,'Params',ReadOnly)
  async def check():
    app=web.Application()
    path='/ws/ioniq5_observe'
    app.router.add_get(path,stream.stream)
    async with TestClient(TestServer(app)) as client:
      origin=str(client.make_url('/')).rstrip('/')
      for suffix,o,status in [('', 'https://foreign.invalid',403),('?target=CAN',origin,400),('?dec=2',origin,400)]:
        with pytest.raises(WSServerHandshakeError) as e:
          await client.ws_connect(path+suffix,origin=o)
        assert e.value.status==status
      assert state==[]
      async with client.ws_connect(path+'?turn=0&dec=1',origin=origin) as ws:
        m=await asyncio.wait_for(ws.receive(),2)
        assert m.type==WSMsgType.TEXT
        value=json.loads(m.data)
        assert value['curve']['nav']=='route' and value['dec']['reason']=='veto'
        assert value['turn']['reason']=='disabled' and value['limits']['reason']=='disabled'
        assert 'secret' not in m.data and 'not-exported' not in m.data
        with pytest.raises(WSServerHandshakeError) as e:
          await client.ws_connect(path,origin=origin)
        assert e.value.status==503
        await ws.send_str("invalid")
        assert (await asyncio.wait_for(ws.receive(),1)).type==WSMsgType.CLOSE
      await asyncio.sleep(.14)
      assert not stream._BUSY.locked() and len(state)==1
  asyncio.run(check())
