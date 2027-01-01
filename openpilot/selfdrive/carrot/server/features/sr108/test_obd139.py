"""Read only synthetic files. Never open a dongle or enqueue an ECU request."""
import asyncio
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import time
from types import SimpleNamespace as NS
import unittest
from unittest.mock import AsyncMock, Mock, patch

from .. import obd_diag
from . import dtc139, ev_energy, obd139


class ObdDisplay(unittest.IsolatedAsyncioTestCase):
  async def asyncSetUp(self):
    self.directory = TemporaryDirectory()
    self.addCleanup(self.directory.cleanup)
    self.live = Path(self.directory.name)/'live.json'
    self.params = NS(get_bool=Mock(return_value=True), get=Mock(return_value=b' AA:BC:00:01:02:03 '))
    self.reader = obd139.ObdReader()
    self.addAsyncCleanup(self.reader.close)
    self.enterContext(patch.object(obd139, 'LIVE', str(self.live)))
    self.snap = dict(connected=True, profile='ev', state='polling', time=time.time(), mac='aa:bc:00:01:02:03',
                     dongle='private', lastError='secret', raw=[1,2], vin='do not send', dids={})

  def save(self):
    self.live.write_text(json.dumps(self.snap))

  async def refresh(self):
    self.reader.next_read = 0
    self.reader.read(self.params)
    await self.reader.task
    return self.reader.read(self.params)

  async def test_freshness_privacy_and_independent_expiry(self):
    self.snap.update(soh=99.3, packPower=-12.5, socBms=54, outdoorTemp=26, auxBatteryVoltage=14.2,
                     moduleTemps=list(range(16)), moduleDeterioration=list(range(32)),
                     tires=[[40,30],[41,28],[40,30],[40,30]], cumEnergyCharged=1400.)
    self.snap['dids'] = {
      '7E4:0101': ['AA', 2], '7E4:0105': ['BB', 17], '7B3:0100': ['CC', 41],
      '7A0:C00B': ['DD', 8], '7E4:0135': ['EE', 191], '7E4:0136': ['FF', 61],
    }
    self.save()
    row = await self.refresh()
    self.assertTrue(row['connected'] and row['configured'])
    self.assertEqual(row['packPower'], -12.5)
    self.assertEqual(row['cumEnergyCharged'], 1400.)
    self.assertEqual(row['moduleTemps'], list(range(5)))
    self.assertEqual(row['moduleTempsHigh'], list(range(5,16)))
    self.assertEqual(row['moduleDeteriorationHigh'], list(range(16,32)))
    self.assertEqual(row['tires'][1], [41,28])
    self.assertGreaterEqual(row['ages']['moduleTempsHigh'],17000)
    self.assertTrue({'mac','dongle','vin','dids','lastError','raw','outdoorTemp','moduleDeterioration'}.isdisjoint(row))
    self.assertNotIn('AA:BC',json.dumps(row))
    self.snap['dids']['7E4:0101'][1] = 13
    self.snap['tires'][2] = ['private', 43]
    self.snap['soh'] = float('nan')
    self.save()
    row = await self.refresh()
    self.assertNotIn('packPower',row)
    self.assertNotIn('moduleTemps',row)
    self.assertIn('moduleTempsHigh',row)
    self.assertNotIn('soh',row)
    self.assertNotIn('tires',row)
    json.dumps(row,allow_nan=False)

  async def test_connected_before_data_and_unknown_sessions(self):
    self.save()
    row = await self.refresh()
    self.assertIs(row['connected'], True)
    self.assertEqual(row['ages'],{})
    self.assertNotIn(self.snap['mac'],json.dumps(row))
    for override in (dict(time=time.time()-4), dict(time=time.time()+5), dict(profile='ice'),
                     dict(connected=False), dict(connected=1), dict(mac='AA:BC:00:01:02:04'), dict(mac=''),
                     dict(mac=None), dict(state='off'), dict(mac='',classicConfigured=1),
                     dict(mac='AA:BC:00:01:02:04',classicConfigured=True), dict(state=None), dict(state='unknown'),
                     dict(state='error:private', connected=False, mac='AA:BC:00:01:02:04'),
                     dict(state='error:private', connected=False, mac='', time=time.time()-4),
                     *(dict(state=s, connected=False, mac='') for s in ('waiting','radio','searching','connecting'))):
      self.live.write_text(json.dumps(dict(self.snap,**override)))
      row = await self.refresh()
      self.assertIsNone(row['connected'],override)
      self.assertNotIn('private',json.dumps(row))
      self.assertEqual(row['ages'],{})
    for data in ('x'*70000, '{', '[]', '{}'):
      self.live.write_text(data)
      self.assertIsNone((await self.refresh())['connected'])
    self.live.unlink()
    self.assertIsNone((await self.refresh())['connected'])
    self.live.symlink_to(Path(self.directory.name)/'missing')
    self.assertIsNone((await self.refresh())['connected'])
    with patch.object(obd139,'_read_file') as file:
      self.params.get.return_value = b'bad-mac'
      self.assertIsNone((await self.refresh())['connected'])
      self.params.get_bool.return_value = False
      self.assertIsNone(await self.refresh())
      file.assert_not_called()

  async def test_only_definite_disconnection_is_red(self):
    for state in ('off', 'disconnected', 'error:private dongle'):
      for mac in ('',self.snap['mac']):
        raw = dict(self.snap,state=state,mac=mac,connected=False,profile='',socBms=65,dids={'7E4:0101':['AA',1]})
        self.live.write_text(json.dumps(raw))
        row = await self.refresh()
        self.assertIs(row['connected'], False)
        self.assertIs(row['configured'], True)
        self.assertEqual(row['ages'],{})
        self.assertNotIn('socBms',row)
        self.assertNotIn('private',json.dumps(row))
    with patch.object(obd139,'_read_file') as file:
      for val in (b'', None):
        self.params.get.return_value = val
        row = await self.refresh()
        self.assertIs(row['configured'], False)
        self.assertIs(row['connected'], False)
      file.assert_not_called()

  async def test_ble_and_classic_producer_verification(self):
    from openpilot.selfdrive.carrot.obd.obdd import Obdd

    address = self.snap['mac'].upper()
    link = NS(dev='/org/bluez/hci0/dev_' + address.replace(':','_'), mac=address, sock=None, target=lambda: address.lower())
    daemon = Obdd(link, lambda _: None)
    daemon.state, daemon.kind, daemon.elm = 'polling', 'ev', object()

    async def publish(expected):
      now = time.monotonic()
      live = daemon.live(daemon.snapshot(now), now)
      self.live.write_text(json.dumps(live))
      row = await self.refresh()
      self.assertIs(row['connected'],expected)
      self.assertNotIn(address, json.dumps(row).upper())
      self.assertNotIn('classicConfigured',row)
      return live

    self.assertEqual((await publish(True))['mac'],address)
    link.dev = None
    await publish(None)  # no matching BLE path or connected classic socket
    link.sock = NS(getpeername=Mock(return_value=(address.lower(),1)))
    live = await publish(True)
    self.assertEqual(live['mac'],'')
    self.assertIs(live['classicConfigured'],True)
    self.assertNotIn(address, json.dumps(live).upper())
    link.target = lambda: 'AA:BC:00:01:02:04'
    await publish(None)
    link.target = lambda: address
    link.sock.getpeername.return_value = ('AA:BC:00:01:02:04',1)
    await publish(None)
    link.sock.getpeername.return_value = (address,1)
    link.mac = 'AA:BC:00:01:02:04'
    await publish(None)
    link.mac = address
    link.sock.getpeername.side_effect = OSError('disconnected')
    await publish(None)
    link.sock.getpeername.side_effect = None
    daemon.kind = 'ice'
    await publish(None)
    daemon.state, daemon.elm = 'connecting', None
    self.assertNotIn('classicConfigured', await publish(None))
    daemon.state,link.sock = 'error:connection lost',None
    self.assertNotIn('classicConfigured', await publish(False))

  async def test_reconnect_cannot_republish_old_measurements(self):
    from openpilot.selfdrive.carrot.obd.obdd import Obdd

    link = NS(dev='/org/bluez/hci0/dev_AA_BC_00_01_02_03', open=Mock())
    daemon = Obdd(link, lambda _: None)
    # An SR client may have been in the background for the entire reconnect.
    daemon.latest[0x7E4, 0x0105] = b'old', time.monotonic() - 10
    daemon.tires_mono = 123
    with patch('openpilot.selfdrive.carrot.obd.obdd.Elm'):
      daemon.step()
    self.assertEqual(daemon.state, 'polling')
    now = time.monotonic()
    live = daemon.live(daemon.snapshot(now), now)
    self.assertTrue(live['connected'])
    self.assertEqual(live['dids'], {})
    self.assertEqual(live['tiresMonoTime'], 0)

  async def test_throttled_off_loop(self):
    ids = []
    with patch.object(obd139,'_read_file',side_effect=lambda: ids.append(threading.get_ident()) or self.snap):
      self.assertIsNone(self.reader.read(self.params))
      for _ in range(10):
        self.reader.read(self.params)
      await self.reader.task
      self.assertTrue(self.reader.read(self.params)['connected'])
      self.assertTrue(self.reader.read(self.params)['connected'])
      self.assertEqual(len(ids),1)
      self.assertNotEqual(ids[0],threading.get_ident())


class FaultCodes(unittest.IsolatedAsyncioTestCase):
  async def asyncSetUp(self):
    self.reader = dtc139.FaultReader()
    self.app = {obd_diag.LOCK:asyncio.Lock(),'params':object()}
    self.request = dict(op='dtc139',id=101,module='BMS')
    self.parked = Mock(return_value=True)
    now = int(time.monotonic()*1000)
    self.live = self.enterContext(patch.object(dtc139,'_read',return_value=(now,True,True,{})))
    answer = dict(ok=True,hex='FF12340FA1',decoded={'dtcs':[dict(code='P1234',ftb='0F',status='A1',raw='ignored')]})
    self.ask = self.enterContext(patch.object(obd_diag,'ask',AsyncMock(return_value=answer)))

  async def run_request(self, **extra):
    return await self.reader.read(self.app,dict(self.request,**extra),self.parked)

  async def test_fixed_read_and_rate_limit(self):
    self.assertEqual(await self.run_request(),dict(module='BMS',state='ok',codes=[['P1234','0F','A1']]))
    self.ask.assert_awaited_once_with(0x7E4, '1902FF')
    self.assertEqual((await self.run_request(module='MCU'))['state'],'busy')
    self.ask.assert_awaited_once()
    self.reader.next_read = 0
    self.ask.return_value = dict(ok=True,hex='FF',decoded={'dtcs':[]})
    self.assertEqual(await self.run_request(module='ADAS'),dict(module='ADAS',state='ok',codes=[]))
    self.ask.assert_awaited_with(0x730,'1902FF')

  async def test_decoder_and_approved_modules(self):
    for name, ecu in dtc139._ECUS.items():
      self.reader.next_read = 0
      self.assertEqual(obd_diag.diag.ECUS[ecu][0],name)
      obd_diag.diag.check(ecu,'1902FF')
      payload = bytes.fromhex('FF12340FA1')
      decoded = obd_diag.diag.decode(ecu,'1902FF',payload)
      self.ask.return_value = dict(ok=True,hex=payload.hex().upper(),decoded=decoded)
      row = await self.run_request(module=name)
      self.ask.assert_awaited_with(ecu,'1902FF')
      self.assertEqual(row,dict(module=name,state='ok',codes=[['P1234','0F','A1']]))

  async def test_no_arbitrary_request_no_activity_when_unsafe(self):
    for extra in (dict(module='UNKNOWN'),dict(module=[]),dict(module='BMS',cmd='clear'),dict(ecu=123),dict(op='other')):
      self.assertEqual((await self.run_request(**extra))['state'],'unavailable')
    async with self.app[obd_diag.LOCK]:
      self.assertEqual((await self.run_request())['state'],'busy')
    self.parked.return_value = False
    self.assertEqual((await self.run_request())['state'],'park')
    self.live.assert_not_called()
    self.parked.return_value = True
    for state in (False, None):
      self.reader.next_read = 0.
      self.live.return_value = (int(time.monotonic()*1000),True,state,{})
      self.assertEqual((await self.run_request())['state'],'unavailable')
    self.ask.assert_not_awaited()

  async def test_recheck_and_invalid_reply(self):
    self.parked.side_effect = [True,False]
    self.assertEqual((await self.run_request())['state'],'park')
    self.ask.assert_not_awaited()
    self.parked.side_effect = [True,True,False]
    self.reader.next_read = 0.
    self.assertEqual((await self.run_request())['state'],'park')
    self.parked.side_effect = None
    for reply in (dict(ok=False),dict(ok=True,hex='FFFF',decoded={'dtcs':[]}),dict(ok=True,hex='FF00')):
      self.reader.next_read = 0.
      self.ask.return_value = reply
      self.assertEqual((await self.run_request())['state'],'unavailable')

  async def test_real_observer_gate(self):
    # No fake Park flag from Android is used. Reuse the C4 observer's source clock.
    states = [
      {}, dict(gearShifter='drive'), dict(gearShifter='neutral'), dict(standstill=False),
      dict(canValid=False), dict(canTimeout=True), dict(vEgo=.5), dict(vEgoRaw=.5),
    ]
    for delta in states:
      state = dict(gearShifter='park',standstill=True,canValid=True,canTimeout=False,vEgo=0.,vEgoRaw=0.)
      event = NS(logMonoTime=10_000_000_000, valid=True, carState=NS(**{**state,**delta}))
      observer = ev_energy.EnergyReader()
      clock = [10.02]
      params = NS(get_bool=lambda _:True,get=lambda _:b'car')
      cp = NS(brand='hyundai',carFingerprint='HYUNDAI_IONIQ_5')
      bus = NS(sub_sock=lambda name, **opts:name, recv_one_or_none=lambda s:event if s=='carState' else None)
      def done(_):
        self.assertEqual(observer.parked(),not delta)
        clock[0] += .25
        self.assertFalse(observer.parked())
        observer.close()
      observer._closed.wait = done
      with patch.object(ev_energy,'time',NS(monotonic=lambda:clock[0])):
        observer._collect(params,lambda _:cp,bus)
