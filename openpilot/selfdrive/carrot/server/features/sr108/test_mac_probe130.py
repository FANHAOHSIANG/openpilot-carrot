"""Private observer tests using only paired loopback and synthetic data."""
from . import scene116, test_mac116


class Probe(test_mac116.TestMac):
  # The inherited smoke tests exercise the unmodified SR129 wire contract.
  async def probe(self, mode='mac', space=True, hint=True, scene=True):
    packet = await self.sr.poll('gps116', instruments=True, visionMode=mode,
                                scene=scene, space=space, macProbe130=hint)
    self.assertEqual(packet['fix'], {'ageMs': 12})
    self.assertEqual(packet['display']['meters'], {'gap': 3})
    return packet['display']

  async def test_android_fallback_keeps_lease(self):
    initial = await self.probe()
    self.assertEqual(initial['macState'], 'waiting')
    self.assertIsNone(initial['visionSource'])
    self.assertNotIn('objects', initial)
    await self.mac.poll(ready=False)
    busy = await self.probe()
    self.assertEqual(busy['macState'], 'busy')
    self.assertEqual(busy['macHold130'], 'mac')
    for step in range(1, 7):
      await self.send_pair(empty=True)
      frame = await self.probe(mode='auto', space=False)
      self.assertEqual(frame['visionSource'], 'mac' if step == 6 else None)
      if step < 6:
        self.assertNotIn('objects', frame)
    self.assertEqual(frame['status'], 'ok')
    self.assertEqual(frame['macState'], 'active')
    self.assertEqual(frame['objects'], [])
    self.assertEqual(frame['lenses'], ['road', 'wide'])
    self.assertTrue(0 < frame['ttl'] <= 650)
    self.now += .7
    self.assertNotIn('objects', await self.probe())
    self.assertNotIn('objects', await self.probe(scene=False))
    self.assertEqual((await self.mac.poll(ready=True))['macState'], 'idle')
    self.viewer.watch.assert_not_called()
    scene116.observations.assert_not_called()

  async def test_explicit_auxiliary_and_failure(self):
    await self.probe()
    await self.send_pair()
    self.assertIsNone((await self.probe())['visionSource'])
    await self.send_pair()
    self.viewer.watch.assert_not_called()
    frame = await self.probe(space=False)
    self.assertEqual([item[0] for item in frame['objects']], ['truck', 'motorcycle'])
    self.viewer.watch.assert_not_called()
    aux = await self.probe()
    self.assertEqual(aux['objects'], frame['objects'])
    self.assertEqual(aux['lamps'], ['local'])
    self.viewer.watch.assert_called_once_with(self.params, space=True, auxiliary=True)
    self.viewer.watch.reset_mock()
    await self.mac.ws.close()
    self.assertNotIn('objects', await self.probe())
    self.viewer.watch.assert_not_called()

  async def test_manual_modes_and_permission(self):
    for mode in ('c4', 'dual'):
      self.assertEqual((await self.probe(mode))['objects'][0][0], 'car')
    self.assertEqual((await self.probe(hint='true'))['visionSource'], 'c4')
    self.viewer.watch.reset_mock()
    for mode in ('android', 'off'):
      self.assertNotIn('objects', await self.probe(mode))
    self.flags.remove('CarrotVisionEnabled')
    self.assertEqual((await self.probe())['status'], 'disabled')
    self.viewer.watch.assert_not_called()
    self.capture.assert_not_called()
