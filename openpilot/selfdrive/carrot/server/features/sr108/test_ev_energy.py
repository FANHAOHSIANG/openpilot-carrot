"""Synthetic SR EV telemetry tests. No CAN sockets, routes or real vehicle identifiers."""
import base64
import binascii
import json
import math
from pathlib import Path
import secrets
import struct
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch
from contextlib import nullcontext

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from . import Service, secure, PROTOCOL, ev_energy
from .ev_energy import BMS, PACK, DASH, Meter, EnergyReader, _sample, _speed, fresh, supported


def packet(addr, counter, amps=100., phase=0, soc=76, optional=True):
  data = bytearray(32)
  data[2] = counter
  if addr == BMS:
    data[10] = 150 if optional else 255
    data[12] = phase << 2
    struct.pack_into('<H', data, 13, 7400)
  if addr == PACK:
    struct.pack_into('<h', data, 8, round(amps*10))
    data[15] = round(soc*2)
    if optional:
      data[6:8] = bytes((189, 192))
      data[10:12] = bytes((20, 23))
      data[14] = 143
    else:
      data[10:12] = bytes((127, 127))
  if addr == DASH:
    struct.pack_into('<H', data, 8, 312)
  checksum = binascii.crc_hqx(data[2:] + addr.to_bytes(2, 'little'), 0) ^ 0x9F5B
  struct.pack_into('<H', data, 0, checksum)
  return bytes(data)


def send(meter, counter, stamp=10., speed=36., src=0, **opts):
  for addr in (DASH, BMS, PACK):
    meter.push(src, addr, packet(addr, counter, **opts), stamp, speed)
  return meter.row


class TestEnergy(unittest.TestCase):
  def test_fingerprint_and_current_speed(self):
    self.assertTrue(supported(NS(brand='hyundai', carFingerprint='HYUNDAI_IONIQ_5')))
    self.assertFalse(supported(NS(brand='hyundai', carFingerprint='HYUNDAI_IONIQ_5_PE')))
    self.assertFalse(supported(NS(brand='other', carFingerprint='HYUNDAI_IONIQ_5')))
    state = NS(valid=True, logMonoTime=10_000_000_000, carState=NS(canValid=True, canTimeout=False, vEgo=10.))
    self.assertEqual(_speed(state, 10.05), 36.)
    self.assertIsNone(_speed(state, 10.4))
    self.assertIsNone(_speed(state, 9.9))
    state.carState.vEgo = math.nan
    self.assertIsNone(_speed(state, 10.1))
    state.carState.vEgo = 12.
    state.carState.canTimeout = True
    self.assertIsNone(_speed(state, 10.1))

  def test_units_sign_and_trip(self):
    m = Meter()
    first = send(m, 255)
    self.assertEqual((first['kw'],first['amps'],first['volts']), (74.,100.,740.))
    self.assertEqual((first['soc'],first['bms'],first['aux'],first['rangeKm']), (76,75,14.3,312))
    self.assertEqual((first['cellMin'],first['cellMax'],first['tempMin'],first['tempMax']), (3.78,3.84,20,23))
    for n in range(100):
      row = send(m,n,10.1+n*.1)
    self.assertEqual(first['session'],row['session'])
    self.assertEqual(row['km'],.1)
    self.assertAlmostEqual(row['dischargeKwh'], 74/360,places=6)
    row = send(m,100,20.1,amps=-25.)
    self.assertEqual(row['kw'],-18.5)
    self.assertGreater(row['regenKwh'],0)
    self.assertFalse(row['charging'])
    self.assertEqual(row['tMs'],20100)
    self.assertNotIn('ageMs',row)
    self.assertLessEqual(fresh(row,20.2)['ageMs'],101)
    self.assertIsNone(fresh(row,20.5))
    self.assertIsNone(fresh(row,19.))
    json.dumps(row, allow_nan=False)

  def test_crc_dlc_bus_skew(self):
    m = Meter()
    for src in (1,2,128):
      self.assertIsNone(send(m,1,src=src))
    m.push(0,BMS,packet(BMS,1),10.,30.)
    m.push(0,PACK,packet(PACK,1),10.07,30.)
    self.assertIsNone(m.row)
    m.push(0,BMS,packet(BMS,2),10.08,30.)
    self.assertIsNone(m.row)
    for bad in (b'', packet(PACK,3)[:16], packet(PACK,3)[:-1]+b'x', packet(BMS,3)):
      self.assertIsNotNone(send(m,2,10.1))
      m.push(0,PACK,bad,10.2,20.)
      self.assertIsNone(m.row)
    self.assertIsNone(send(m,5,10.5,soc=110))
    self.assertIsNone(send(m,6,10.6,amps=3276.7))
    self.assertIsNone(send(m,7,10.7,speed=math.nan))

  def test_discontinuities_do_not_count_as_driving(self):
    m = Meter()
    first = send(m,22)
    self.assertEqual(first,send(m,22,10.1))
    resumed = send(m,23,12.)
    self.assertNotEqual(first['session'],resumed['session'])
    self.assertEqual(resumed['km'],0.)
    plugged = send(m,24,12.1,speed=0.,amps=-50.,phase=1)
    self.assertTrue(plugged['charging'])
    self.assertNotEqual(resumed['session'],plugged['session'])
    second = send(m,25,12.2,speed=0.,amps=-50.,phase=1)
    self.assertEqual(second['regenKwh'],0.)
    self.assertEqual(second['km'],0.)
    last = send(m,26,12.3)
    self.assertNotEqual(last['session'],plugged['session'])
    self.assertEqual(last['dischargeKwh'],0.)
    self.assertEqual(last['regenKwh'],0.)

  def test_optional_data_and_batch_validity(self):
    m = Meter()
    row = send(m,4,optional=False)
    self.assertFalse({'bms','cellMin','cellMax','tempMin','tempMax','aux'}.intersection(row))
    m.push(0,DASH,b'wrong',10.1,30.)
    self.assertNotIn('rangeKm',m.row)
    valid = NS(valid=True, logMonoTime=11_000_000_000,
               can=[NS(src=0,address=x,dat=packet(x,5)) for x in (BMS,PACK)])
    _sample(m,valid,10.,11.05)
    self.assertEqual(m.row['soc'],76.)
    self.assertNotIn('rangeKm',m.row)
    _sample(m,valid,None,11.06)
    self.assertIsNone(m.row)
    _sample(m,valid,10.,11.6)
    self.assertIsNone(m.row)
    valid.valid = False
    _sample(m,valid,10.,11.07)
    self.assertIsNone(m.row)


class TestLifecycle(unittest.TestCase):
  def test_no_subscription_on_missing_or_inactive_car(self):
    reader, bus = EnergyReader(), Mock()
    params = NS(get_bool=lambda k:False, get=Mock())
    reader._collect(params, Mock(), bus)
    params.get.assert_not_called()
    params.get_bool = lambda k: True
    params.get.return_value = None
    reader._collect(params, Mock(), bus)
    params.get.return_value = b'unknown'
    reader._collect(params, lambda _: NS(brand='hyundai', carFingerprint='KIA_EV6'), bus)
    bus.sub_sock.assert_not_called()
    reader.close()
    self.assertIsNone(reader.read())

  def test_paired_stream_outlives_background_and_expires(self):
    # Exercise both versions of the Cap'n Proto reader API.
    for wrap in (nullcontext, lambda obj: obj):
      for stop in ('power','fingerprint'):
        clock = [0]
        rows = []
        reader = EnergyReader()
        params = NS(get_bool=lambda k: stop!='power' or clock[0]<65,
                    get=lambda k: b'current' if stop!='fingerprint' or clock[0]<65 else b'changed')
        cp = NS(brand='hyundai',carFingerprint='HYUNDAI_IONIQ_5')
        decode = Mock(return_value=wrap(cp))
        issued = set()
        def pull(sock):
          tick = clock[0]
          stamp = 10_000_000_000 + tick * 100_000_000
          if sock == 'carState':
            return NS(valid=True,logMonoTime=stamp,carState=NS(vEgo=10.,canValid=True,canTimeout=False))
          if tick in issued:
            return None
          issued.add(tick)
          frames = [NS(src=0,address=a,dat=packet(a,tick)) for a in (BMS,PACK)]
          return NS(valid=True,logMonoTime=stamp,can=frames)
        def advance(_delay):
          rows.append(reader._latest)
          clock[0] += 1
          if clock[0] > 115:
            self.fail('observer did not stop')
        reader._closed.wait = advance
        bus = NS(sub_sock=lambda name, **opts: name, recv_one_or_none=pull)
        with patch.object(ev_energy,'time',NS(monotonic=lambda:10.01+clock[0]*.1)):
          reader._collect(params,decode,bus)
        self.assertGreaterEqual(len(rows),65)
        self.assertLessEqual(len(rows),103 if stop == 'fingerprint' else 68)
        self.assertEqual(rows[0]['session'],rows[-1]['session'])
        self.assertAlmostEqual(rows[-1]['km'],(len(rows)-1)/1000)
        decode.assert_called_once_with(b'current')
        reader.close()
        self.assertIsNone(reader.read())


class TestPairedEnergy(unittest.IsolatedAsyncioTestCase):
  async def test_paired_display_and_omission(self):
    with TemporaryDirectory() as root:
      app = web.Application()
      cached = dict(set=95,active=False)
      app['params'] = object()
      app['sr_preview_clients'] = {}
      app['sr_instruments'] = lambda: cached
      service = Service(Path(root))
      key = secrets.token_bytes(16)
      service.key_path = Path(root)/'temporary-pair'
      service.key_path.write_bytes(key)
      sample = fresh(send(Meter(),1),10.1)
      service.energy.read = Mock(side_effect=[sample,None,ValueError('missing')])
      app.router.add_get('/ws/sr110',service.connect)
      app.router.add_get('/ws/sr108',service.connect)
      app.on_cleanup.append(service.shutdown)
      async with TestClient(TestServer(app)) as client:
        ws = await client.ws_connect('/ws/sr110', origin='http://localhost', protocols=(secure.PROTOCOL,))
        server = await ws.receive_str()
        challenge = secrets.token_hex(16)
        await ws.send_str(challenge)
        prefix = f'sr110/{server}/{challenge}/'
        async def read(n, instruments):
          req = json.dumps(dict(id=n,op='gps116',instruments=instruments)).encode()
          await ws.send_str(base64.b64encode(secure.crypt(key, (prefix+f'c/{n}').encode(), req, True)).decode())
          raw = base64.b64decode(await ws.receive_str())
          return json.loads(secure.crypt(key, (prefix+f's/{n}').encode(), raw, False))
        self.assertNotIn('display',await read(1,False))
        self.assertEqual((await read(2,True))['display']['meters'],dict(cached,ev=sample))
        self.assertNotIn('ev',cached)
        self.assertEqual((await read(3,True))['display']['meters'],cached)
        self.assertEqual((await read(4,True))['display']['meters'],cached)
        await ws.close()
        service.key_path.unlink()
        ws = await client.ws_connect('/ws/sr108', origin='http://localhost', protocols=(PROTOCOL,))
        await ws.send_json(dict(id=5,op='gps116',instruments=True))
        self.assertNotIn('display',await ws.receive_json())
        await ws.close()
        self.assertEqual(service.energy.read.call_count,3)


if __name__ == '__main__':
  unittest.main()
