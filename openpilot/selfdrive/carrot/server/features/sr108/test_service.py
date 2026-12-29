import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from aiohttp import WSServerHandshakeError, web
from aiohttp.test_utils import TestClient, TestServer

from . import PROTOCOL, Service, register, valid_xy


class TestService(unittest.IsolatedAsyncioTestCase):
  async def test_network(self):
    with TemporaryDirectory() as temp:
      app = web.Application()
      register(app, Path(temp))
      async with TestClient(TestServer(app)) as client:
        with self.assertRaises(WSServerHandshakeError):
          await client.ws_connect('/ws/sr108', protocols=(PROTOCOL,), origin='https://example.org')
        ws = await client.ws_connect('/ws/sr108', protocols=(PROTOCOL,), origin='http://localhost')
        for op, error in [('install','confirm'), ('route','coordinates'), ('drive','unknown'), ('gps116','unknown'),
                          ('mapUpdate116','unknown'), ('mapCheck116','unknown')]:
          await ws.send_json({'op':op, 'id':1})
          self.assertEqual((await ws.receive_json())['error'], error)
        await ws.send_json({'op':'status','id':2})
        self.assertFalse((await ws.receive_json())['ready'])
        await ws.close()
        self.assertFalse(list(Path(temp).iterdir()))

  def test_locations(self):
    for p in (None, [True, 24], [121, float('nan')], [121, 90], [24, 121], [121]):
      self.assertFalse(valid_xy(p))
    self.assertTrue(valid_xy([120.968, 24.804]))

  @unittest.skipUnless(os.environ.get('SR108_TEST_DATA'), 'set SR108_TEST_DATA to a prepared routing folder')
  async def test_taiwan(self):
    s = Service(Path(os.environ['SR108_TEST_DATA']))
    start, end = [120.968, 24.804], [121.04039, 24.80749]
    try:
      results = await s.handle({}, dict(op='search', start=start, query='高鐵新竹站'))
      self.assertTrue(results['places'])
      for query in ('300新竹市東區光復路二段101號', '臺北市信義區信義路５段７號', '新竹縣竹北市高鐵七路6號'):
        match = await s.handle({}, dict(op='search', start=start, query=query))
        self.assertEqual(match['places'][0]['accuracy'], 'rooftop')
      near = await s.handle({}, dict(op='search', start=start, query='新竹市光復路二段9999號'))
      self.assertEqual(near['places'][0]['accuracy'], 'approximate')
      self.assertNotIn('9999', near['places'][0]['place_name'])
      choices = await s.handle({}, dict(op='choices', start=start, end=end, traffic=True))
      self.assertTrue(choices['choices'])
      self.assertNotIn('_path',choices['choices'][0])
      r = await s.handle({}, dict(op='route', start=start, end=end, style='fast'))
      self.assertGreater(r['distance'], 7000)
      self.assertEqual(r['steps'][-1]['at'],len(r['path'])-1)
      self.assertEqual(r['steps'][-1]['action'], '抵達目的地')
      from . import traffic
      import json
      import time
      # Synthetic congestion measured along a real Taiwan route.
      line = {'type':'LineString','coordinates':r['path']}
      grid = traffic.build(json.dumps([dict(SectionID='sim',Geometry=line)]).encode())
      s.traffic.sources=(('Freeway',grid,{'sim':(12,time.time()-5)}),)
      report=traffic.estimate(r['path'],r['steps'],s.traffic.sources,time.time())
      self.assertGreater(report['coverage'],90)
      self.assertGreater(report['extra'],60)
      choices=await s.handle({},dict(op='choices',start=start,end=end,traffic=True))
      fast=next(row for row in choices['choices'] if row['style']=='fast')
      self.assertGreater(fast['duration'],fast['baseline'])
      print('Hsinchu synthetic traffic',report['coverage'],'percent, delay',report['extra'],'seconds')
    finally:
      await s.shutdown(None)
