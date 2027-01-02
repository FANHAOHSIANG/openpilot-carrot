"""Run directly. Real local Places schema, deterministic HTTP doubles and no credentials."""
import asyncio
from datetime import datetime, timezone
from importlib.util import module_from_spec, spec_from_file_location
import json
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
import time
import types
from urllib.parse import urlparse, parse_qs
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent
PKG = '_parking143_test'
sys.modules[PKG] = types.ModuleType(PKG)
sys.modules[PKG].__path__ = [str(ROOT)]
spec = spec_from_file_location(PKG + '.parking143', ROOT / 'parking143.py')
p = module_from_spec(spec)
spec.loader.exec_module(p)
NOW = '2026-12-01T03:00:00+08:00'
AT = int(datetime.fromisoformat(NOW).timestamp()*1000)
CENTER = [120.25, 23.18]


def pos(x, y):
  return {'PositionLon':x, 'PositionLat':y}


def base(name, x, key='A'):
  return {'CarParkID':key, 'CarParkName':{'Zh_tw':name}, 'Address':'臺南市麻豆區', 'EVRechargingAvailable':1,
          'CarParkPosition':pos(x,23.18), 'FareDescription':'小客車每小時 30 元'}


def live(stamp=NOW):
  return dict(CarParkID='A', TotalSpaces=500, AvailableSpaces=100, DataCollectTime=stamp, ServiceStatus=1,
              Availabilities=[{'SpaceType':2, 'NumberOfSpaces':400, 'AvailableSpaces':100},
                              {'SpaceType':1, 'NumberOfSpaces':100, 'AvailableSpaces':0}])


def data():
  return {p.BASIC:[base('汽車停車場', 120.251),base('很遠',120.35,'D')],
          p.LIVE:[live()],
          p.ENTRY:[dict(CarParkID='A', Exits=[dict(Position=pos(120.251,23.18))],
                        Entrances=[dict(Position=pos(120.9,23.18)), dict(Position=pos(120.2511,23.181))])],
          p.FEE:[dict(CarParkID='A',HourlyRates=[dict(SpaceType=1,RatePrice=40,RateQualifier=60)])]}


class MockTraffic:
  def __init__(self):
    self.calls, self.urls, self.config = [], [], {'mode':'tdx'}
    self.generation, self.blocked, self.task = object(), 0., None
    self.retry, self.feeds, self.error = time.monotonic()+100., data(), None

  async def access(self, http):
    return object()

  async def data(self, http, url, token):
    assert url.startswith(p.BASE) and '120.25' not in url and '23.18' not in url
    self.calls.append(time.monotonic())
    self.urls.append(url)
    if self.error:
      raise self.error
    parsed = urlparse(url)
    kind, scope, code = parsed.path.split('/')[-3:]
    assert (scope, code) == ('City', 'Tainan')
    q = parse_qs(parsed.query)
    n, start = int(q['$top'][0]), int(q['$skip'][0])
    rows = self.feeds[kind]
    return json.dumps({p.LISTS[kind]:rows[start:start+n], 'TotalCount':len(rows)}).encode()


class Parking(unittest.IsolatedAsyncioTestCase):
  def setUp(self):
    td = TemporaryDirectory()
    self.addCleanup(td.cleanup)
    root = Path(td.name)
    db = sqlite3.connect(root/'taiwan.places')
    db.executescript("""
      CREATE TABLE meta(key TEXT, value TEXT);
      INSERT INTO meta VALUES ('version','2');
      CREATE TABLE stop(kind TEXT, name TEXT, area TEXT, lat REAL, lon REAL);
      INSERT INTO stop VALUES ('parking','汽車停車場','臺南市麻豆區',23.18,120.251);
      INSERT INTO stop VALUES ('parking','停車場','台南市麻豆區',23.18,120.255);
      INSERT INTO stop VALUES ('parking','太遠','台南市麻豆區',23.18,120.26);
      INSERT INTO stop VALUES ('fuel','加油站','台南市麻豆區',23.18,120.251);
    """)
    db.commit()
    db.close()
    self.traffic = MockTraffic()
    self.client = p.Parking143(root, self.traffic)
    self.req = {'op':'parking143', 'start':CENTER, 'online':True}
    clock = patch.object(p.time, 'time', return_value=AT/1000)
    clock.start()
    self.addCleanup(clock.stop)

  async def fetch(self, **extra):
    return await self.client.query(object(),{**self.req,**extra})

  async def test_offline_bounds_and_bad_request(self):
    res = await self.fetch(online=False)
    self.assertEqual(res['parkingStatus'], 'offline')
    self.assertEqual([r['name'] for r in res['parking']], ['汽車停車場','停車場'])
    self.assertIsNone(res['parking'][0]['available'])
    for q in [dict(city='../x'),dict(start=[23,120]),dict(start=[120,float('nan')]),dict(online='yes')]:
      self.assertFalse((await self.fetch(**q))['parking'])
    self.traffic.config['mode']='public'
    self.assertEqual((await self.fetch())['parkingStatus'],'no_key')
    self.assertFalse(self.traffic.urls)

  async def test_online_cache_and_types(self):
    res = await self.fetch()
    self.assertEqual(res['parkingStatus'],'ok')
    self.assertEqual(len(res['parking']),2)
    first = res['parking'][0]
    self.assertEqual((first['source'], first['available'], first['total'], first['updatedMs']),('tdx',0,100,AT))
    self.assertEqual((first['feeHourly'],first['entrance'],first['charge']), (30,[120.2511,23.181],True))
    self.assertEqual(await self.fetch(city='台南市'),res)
    self.assertEqual(len(self.traffic.urls),3)
    with patch.object(p.time,'time',return_value=AT/1000+180):
      stale = await self.fetch()
    self.assertIsNone(stale['parking'][0]['available'])
    self.assertEqual(stale['parkingStatus'],'stale')

  async def test_invalid_closed_and_sparse(self):
    for stamp in (None,'2026-12-01T03:00:00','2100-01-01T12:00:00Z','invalid'):
      item = p.dynamic(live(stamp))
      out,_ = p.combine([], 'Tainan', CENTER, {p.BASIC:{'A':p.basic(data()[p.BASIC][0])},p.LIVE:{'A':item}}, AT)
      self.assertIsNone(out[0]['available'])
    for count in (-1, None, False, 101):
      row = live()
      row['Availabilities'][1]['AvailableSpaces'] = count
      self.assertIsNone(p.dynamic(row)[1])
    self.traffic.feeds[p.LIVE][0]['ServiceStatus']=2
    self.assertEqual([r['name'] for r in (await self.fetch())['parking']], ['停車場'])

  async def test_fees(self):
    for value in ('30 元/時，假日 50 元','機車每小時15元','月租 2000 元','每小時 30 元 (08-17)'):
      self.assertIsNone(p.hourly(value))
    self.traffic.feeds[p.BASIC][0].pop('FareDescription')
    self.assertEqual((await self.fetch())['parking'][0]['feeHourly'],40)
    rate = self.traffic.feeds[p.FEE][0]
    rate['HourlyRates'][0]['Restriction']='里民'
    self.assertIsNone(p.rates(rate)[1])

  async def test_paging_quota(self):
    with patch.object(p, 'PAGE', 1):
      res = await self.fetch()
    self.assertEqual(res['parking'][0]['available'],0)
    self.assertIn('$skip=1', self.traffic.urls[1])
    self.assertEqual(len(self.traffic.urls),4)
    self.client.cache.clear()
    self.traffic.calls.append(time.monotonic())
    self.assertEqual((await self.fetch())['parkingStatus'],'quota')

  async def test_denied_or_disconnected(self):
    for code, expected in [(403,'denied'),(500,'error'),(429,'quota')]:
      error = ValueError('never relay raw diagnostics')
      error.status = code
      self.traffic.error = error
      out = await self.fetch(city='Tainan')
      self.assertEqual(out['parkingStatus'],expected)
      self.assertEqual(len(out['parking']),2)
      self.assertNotIn('diagnostics',json.dumps(out))

  async def test_busy(self):
    self.client.busy=True
    self.assertEqual((await self.fetch())['parkingStatus'], 'error')
    self.assertFalse(self.traffic.urls)


if __name__ == '__main__':
  unittest.main()
