import asyncio
import json
import socket
import ssl
from pathlib import Path
from datetime import datetime, timezone
from tempfile import TemporaryDirectory
import time
from unittest.mock import AsyncMock, patch
import unittest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from . import register, traffic

LINE = "LINESTRING (120.0 24,120.005 24,120.01 24)"
PATH = [[120.,24.],[120.005,24.],[120.01,24.]]
STEPS = [dict(at=0,seconds=60),dict(at=2,seconds=0)]


def payload(speed, when):
  return json.dumps(dict(LiveTraffics=[dict(SectionID="A",TravelSpeed=speed,
    DataCollectTime=datetime.fromtimestamp(when,timezone.utc).isoformat())])).encode()


def grid():
  return traffic.build(f'<XML xmlns="urn:test"><SectionShapes><SectionShape><SectionID>A</SectionID><Geometry>{LINE}</Geometry></SectionShape></SectionShapes></XML>'.encode())


class RoadTest(unittest.IsolatedAsyncioTestCase):
  def test_alignment(self):
    now = time.time()
    values = traffic.speeds(payload(18,now-60),now)
    feeds = [('Freeway',grid(),values)]
    estimate = traffic.estimate(PATH,STEPS,feeds,now)
    self.assertEqual(estimate['coverage'],100)
    self.assertTrue(139 <= estimate['extra'] <= 146)
    self.assertEqual(estimate['bands'][0][2],3)
    self.assertIsNone(traffic.estimate(PATH[::-1],STEPS,feeds,now))
    self.assertIsNone(traffic.estimate([[x,y+.001] for x,y in PATH],STEPS,feeds,now))
    self.assertIsNone(traffic.estimate(PATH,STEPS,feeds+[('Highway',grid(),values)],now))
    self.assertIsNone(traffic.estimate(PATH,STEPS,feeds,now+130))
    for speed,offset in [(-99,0),(0,0),(60,30),(24,-181)]:
      self.assertFalse(traffic.speeds(payload(speed,now+offset),now))
    rows = [dict(style='fast',duration=60,_path=PATH,_steps=STEPS),
            dict(style='free',duration=90,_path=PATH[::-1],_steps=STEPS)]
    traffic.apply_choices(rows,feeds)
    self.assertEqual(rows[0]['style'],'free')
    self.assertNotIn('_path',rows[1])

  async def test_cache(self):
    with TemporaryDirectory() as tmp:
      obj = traffic.Traffic(Path(tmp)/'key.json')
      obj.configure(dict(mode='tdx',client_id='test',client_secret='private-secret'))
      self.assertNotIn('private-secret',json.dumps(obj.status()))
      self.assertEqual(obj.path.stat().st_mode & 0o777,0o600)
      async def stub(http,url,token=None,form=None):
        if form:
          return b'{"access_token":"token","expires_in":999}'
        self.assertEqual(token,'token')
        if 'SectionShape' in url:
          return json.dumps([dict(SectionID='A',Geometry=LINE)]).encode()
        return payload(25,time.time()-10)
      with patch.object(traffic,'download',side_effect=stub) as fetch:
        obj.start(True)
        obj.start(True)
        await obj.task
        self.assertEqual(fetch.await_count,5)
        self.assertEqual(obj.status()['sources'],['Freeway','Highway'])
        self.assertEqual(obj.profile_count,2)
        obj.start(True)
        self.assertEqual(fetch.await_count,5)
        # Simulate the next scheduled refresh, outside the rolling minute.
        obj.calls = [t-61 for t in obj.calls]
        await obj.refresh(True)
        self.assertEqual(fetch.await_count,7)
      with patch.object(traffic,'download',side_effect=OSError):
        await obj.refresh(True)
        self.assertFalse(obj.sources)
      obj.configure(dict(mode='off'))
      self.assertNotIn('private-secret',obj.path.read_text())
      obj.start(True)
      self.assertIsNone(obj.task)

  async def test_restart(self):
    from . import Service
    with TemporaryDirectory() as tmp:
      path = Path(tmp)/'private.json'
      s = Service(Path(tmp))
      s.key_path = path.with_name('key')
      s.display_prefs({'prefs':{'light':False,'zoom':1.2,'home':{'lat':24},'secret':'x','stable':0}})
      self.assertEqual(s.display_prefs({}), {'prefs':{'light':False,'zoom':1.2}})
      t = traffic.Traffic(path)
      t.configure(dict(mode='tdx',client_id='abc',client_secret='secret',interval=120))
      s.traffic = t
      with patch.object(t,'start') as start:
        await s.handle({},dict(op='status',traffic=True))
        start.assert_not_called()
      async def stub(http,url,token=None,form=None):
        if form:
          return b'{"access_token":"token","expires_in":999}'
        if 'SectionShape' in url:
          return json.dumps([dict(SectionID='A',Geometry=LINE)]).encode()
        return payload(25,time.time()-10)
      with patch.object(traffic,'download',side_effect=stub) as fetch:
        await t.refresh(True)
        self.assertEqual(fetch.await_count,5)
        self.assertGreater(t.retry-time.monotonic(),119)
        t = traffic.Traffic(path)
        self.assertEqual(t.status()['interval'],120)
        self.assertNotIn('secret',str(t.status()))
        await t.refresh(True)
        self.assertEqual(fetch.await_count,8)
        self.assertEqual(t.status()['sources'],['Freeway','Highway'])
        t.configure(dict(mode='tdx',reuse=True,interval=60))
        self.assertEqual(t.config['client_secret'],'secret')
        self.assertEqual(t.interval(),60)
        with self.assertRaises(ValueError):
          t.configure(dict(mode='tdx',reuse=True,interval=1))

  async def test_auth_retry_once(self):
    with TemporaryDirectory() as tmp:
      obj = traffic.Traffic(Path(tmp)/'key.json')
      obj.configure(dict(mode='tdx',client_id=' test \u200b\n+1',client_secret='pr\ufeffivate \t-secret'))
      obj.token, obj.expiry = 'expired', time.monotonic()+999
      requests = []
      async def stub(http,url,token=None,form=None):
        requests.append((url,token))
        if form:
          self.assertEqual(form,dict(grant_type='client_credentials',client_id='test+1',client_secret='private-secret'))
          return b'{"access_token":"fresh","expires_in":888}'
        if token=='expired':
          raise traffic.TrafficError('unauthorized',401)
        if token!='fresh':
          raise OSError()
        if 'SectionShape' in url:
          return json.dumps([dict(SectionID='A',Geometry=LINE)]).encode()
        return payload(25,time.time()-10)
      with patch.object(traffic,'download',side_effect=stub):
        await obj.refresh(True)
      state=obj.status()
      self.assertEqual(state['tdx'],'ok')
      self.assertEqual(state['tdxDiag']['token_retries'],1)
      self.assertEqual(state['tdxDiag']['calls'],5)
      self.assertEqual([req[1] for req in requests],['expired',None,'fresh','fresh','fresh','fresh'])
      self.assertNotIn('private-secret',str(state))
      self.assertNotIn('fresh',str(state))
      obj.configure(dict(mode='tdx',reuse=True,interval=120))
      self.assertEqual(obj.token,'fresh')
      self.assertEqual(obj.status()['sources'],['Freeway','Highway'])
      with patch.object(traffic,'download',side_effect=OSError) as fetch:
        obj.start(True)
        await obj.task
        self.assertEqual(fetch.await_count,1) # Public fallback only. No quota bypass.
        self.assertEqual(obj.status()['tdxDiag']['cause'],'rate_limit')
        self.assertGreater(obj.status()['tdxDiag']['retry_sec'],0)
        obj.configure(dict(mode='tdx',reuse=True,interval=120))
        obj.start(True)
        self.assertTrue(obj.task.done())

  async def test_rejected_twice_and_fallback(self):
    with TemporaryDirectory() as tmp:
      obj=traffic.Traffic(Path(tmp)/'key.json')
      obj.configure(dict(mode='tdx',client_id='test',client_secret='secret'))
      async def stub(http,url,token=None,form=None):
        if form:
          return b'{"access_token":"old","expires_in":900}'
        if token:
          raise traffic.TrafficError('unauthorized',401)
        if 'SectionShape' in url:
          return json.dumps([dict(SectionID='A',Geometry=LINE)]).encode()
        return payload(45,time.time()-15)
      with patch.object(traffic,'download',side_effect=stub):
        await obj.refresh(True)
      s=obj.status()
      self.assertEqual((s['sources'],s['tdx']),(['Public'],'failed'))
      self.assertEqual((s['tdxDiag']['stage'],s['tdxDiag']['http']),('shape',401))
      self.assertEqual((s['tdxDiag']['token_retries'],s['tdxDiag']['calls']),(1,2))
      self.assertIsNone(obj.token)

  async def test_safe_diagnosis(self):
    for err, cause in ((asyncio.TimeoutError(),'timeout'),(ssl.SSLError('private-secret'),'tls'),
                       (socket.gaierror('private-secret'),'dns'),(OSError('private-secret'),'network'),
                       (ValueError('private-secret'),'invalid'),(traffic.TrafficError('forbidden',403),'forbidden'),
                       (traffic.TrafficError('rate_limit',429,120),'rate_limit')):
      with self.subTest(cause=cause), TemporaryDirectory() as tmp:
        obj=traffic.Traffic(Path(tmp)/'key.json')
        obj.configure(dict(mode='tdx',client_id='test',client_secret='private-secret'))
        with patch.object(traffic,'download',side_effect=err):
          await obj.refresh(True)
        diag=obj.status()['tdxDiag']
        self.assertEqual((diag['stage'],diag['cause'],diag['calls']),('auth',cause,0))
        self.assertNotIn('private-secret',str(obj.status()))
        if cause=='rate_limit':
          self.assertEqual(diag['http'],429)
          self.assertGreater(diag['retry_sec'],60)
          obj.configure(dict(mode='tdx',reuse=True))
          self.assertGreater(obj.retry,time.monotonic()+60)

  async def test_http_protocol(self):
    app=web.Application()
    async def reject(r):
      self.assertEqual(r.content_type,'application/x-www-form-urlencoded')
      self.assertEqual((await r.post())['client_secret'],'abc+123')
      return web.json_response({'error':'invalid_client','error_description':'abc+123'},status=401)
    async def limited(r):
      self.assertEqual(r.headers['Authorization'],'Bearer test-token')
      return web.Response(status=429,headers={'Retry-After':'320'})
    app.router.add_post('/token',reject)
    app.router.add_get('/limited',limited)
    async with TestServer(app) as server, traffic.aiohttp.ClientSession() as http:
      with self.assertRaises(traffic.TrafficError) as ex:
        await traffic.download(http,server.make_url('/token'),form={'client_secret':'abc+123'})
      self.assertEqual((ex.exception.status,str(ex.exception)),(401,'invalid_client'))
      with self.assertRaises(traffic.TrafficError) as ex:
        await traffic.download(http,server.make_url('/limited'),token='test-token')
      self.assertEqual((ex.exception.status,ex.exception.retry),(429,320))

  async def test_partial(self):
    with TemporaryDirectory() as tmp:
      obj=traffic.Traffic(Path(tmp)/'key.json')
      obj.configure(dict(mode='tdx',client_id='test',client_secret='secret'))
      async def stub(http,url,token=None,form=None):
        if form:return b'{"access_token":"ok","expires_in":900}'
        if 'SectionShape' in url:
          return json.dumps([dict(SectionID='A',Geometry=LINE)]).encode()
        return payload(45,time.time()-(181 if 'Highway' in url else 10))
      with patch.object(traffic,'download',side_effect=stub):
        await obj.refresh(True)
      s=obj.status()
      self.assertEqual(s['tdx'],'partial')
      self.assertEqual(s['sources'],['Freeway'])
      self.assertEqual([s['tdxDiag'][k] for k in ('stage','cause','dataset')],['live','no_fresh','Highway'])

  async def test_web(self):
    with TemporaryDirectory() as tmp:
      app=web.Application()
      register(app,Path(tmp))
      async with TestClient(TestServer(app)) as client:
        self.assertEqual((await client.get('/api/sr112/traffic')).status,200)
        self.assertEqual((await client.post('/api/sr112/traffic',json={'mode':'off'})).status,403)


async def probe():
  import aiohttp
  async with aiohttp.ClientSession() as http:
    for filename in ('SectionShape.xml','LiveTraffic.xml'):
      try:
        raw=await traffic.download(http,traffic.PUBLIC+filename)
        first=next(traffic.records(raw),({},None))
        print(filename,len(raw),'fields',list(first[0]),'source timestamp',first[0].get('DataCollectTime'),first[1])
        print('grid or fresh sections',len(traffic.build(raw) if 'Shape' in filename else traffic.speeds(raw,time.time())))
      except Exception as exc:
        print('Public feed unavailable',filename,type(exc).__name__,str(exc)[:120])


if __name__=='__main__':
  asyncio.run(probe())
