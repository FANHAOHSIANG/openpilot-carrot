"""Deterministic timing, per-side freshness and link fallback. No vehicle imports."""
import unittest
from unittest.mock import patch
from types import SimpleNamespace as S
from pathlib import Path
import tempfile
from openpilot.selfdrive.vasm import daemon, hud, link
from openpilot.selfdrive.vasm.engine import Gate


class TestWindow(unittest.TestCase):
  def test_slow_and_old(self):
    gate = Gate()
    for slot in range(4):
      scores = (.95,None) if slot%2 == 0 else (None,.95)
      gate.update(1_000_000_000+slot*300_000_000,scores,800_000_000)
    self.assertEqual(gate.positive,[1600000000,1900000000])
    with tempfile.TemporaryDirectory() as d:
      state = Path(d)/'state'
      daemon.publish(1900000000,(True,True),state,gate.positive)
      self.assertEqual(hud.read(1901000000,state),(False,True))
      self.assertEqual(hud.read(2200000000,state),(False,False))
    gate.update(3000000000,(.99,.98),800000000)
    self.assertEqual(gate.positive,[0,0])

  def test_handoff(self):
    from unittest.mock import Mock
    client,detector,remote = Mock(),Mock(),Mock()
    clock=[1.]
    def frame(timeout_ms):
      clock[0]+=.22
      client.timestamp_eof=int(clock[0]*1e9)
      return object()
    client.recv.side_effect=frame
    remote.ready.side_effect=[False]*4+[True]*3+[False]*4+[True]*2
    remote.predict.side_effect=[(.96,.97),(.98,.99),TimeoutError(),(.94,.99),(.95,.97)]
    detector.single.return_value=.95
    sm=Mock()
    with patch.object(daemon,'requested',side_effect=[True]*13+[False]), patch.object(daemon,'allowed',return_value=True), \
         patch.object(daemon,'publish') as out,patch.object(daemon.time,'monotonic',side_effect=lambda:clock[0]), \
         patch.object(daemon.time,'monotonic_ns',side_effect=lambda:int(clock[0]*1e9)):
      daemon.observe(client,sm,4,detector,Gate(),remote,Mock())
    values=[v.args[1] for v in out.call_args_list]
    self.assertEqual(values[4:7],[hud.OFF,(True,True),hud.OFF])
    self.assertEqual(values[-3:],[hud.OFF,(True,True),hud.OFF])
    self.assertEqual([v.args[1] for v in detector.single.call_args_list],[0,1]*4)
    remote.reset.assert_called_once()

  def test_link_loss(self):
    with tempfile.TemporaryDirectory() as d, patch.object(link,'LINK',Path(d)/'link'), patch.object(link,'OFFER',Path(d)/'offer'):
      builder=S(mac_display=True)
      rec={'vehicle_network_address':'192.168.8.9'}
      link.advertise(builder,rec)
      self.assertEqual(link.fresh(link.LINK,.85),rec['vehicle_network_address'])
      builder.mac_display=False
      link.advertise(builder,rec)
      self.assertIsNone(link.fresh(link.LINK,.85))


if __name__ == '__main__':
  unittest.main()
