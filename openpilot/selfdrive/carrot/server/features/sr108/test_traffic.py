import asyncio
import json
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
