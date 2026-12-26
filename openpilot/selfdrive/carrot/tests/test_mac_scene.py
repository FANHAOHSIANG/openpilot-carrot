import hmac
import json
from pathlib import Path
import socket
import struct
import tempfile
import time
import unittest
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

from openpilot.selfdrive.carrot import mac_scene as scene, mac_scene_draw as draw
from tools.jetlink.hud_protocol import encode_snapshot


class MacSceneTest(unittest.TestCase):
  def setUp(self):
    tmp = tempfile.TemporaryDirectory()
    self.addCleanup(tmp.cleanup)
    self.path = Path(tmp.name) / 'scene'
    self.rx = scene.SceneReceiver(self.path)
    self.addCleanup(self.rx.close)
    self.now = time.monotonic()
    self.key = bytes(range(32))
    self.rx.pending[17] = self.now, self.key
    self.points = [['car', 0., 21.], ['person', 3., 8.]]

  def pack(self, points, fid=17):
    body = struct.pack('!I', fid) + json.dumps(points).encode()
    return body + hmac.digest(self.key, body, 'sha256')

  def test_fail_closed(self):
    for bad in ([['person', 0, 88]], [['car', True, 8]], [['bad', 0, 4]], [['car', float('nan'), 12]],
                [['car', 0, 1]]*17, [['truck', 2]], None):
      self.rx.accept(self.pack(bad), self.now)
    packet = self.pack(self.points)
    for bad in (b'', packet[:-1], packet + b'X', b'a'*1201, self.pack(self.points, 18)):
      self.rx.accept(bad, self.now)
    self.rx.accept(packet, self.now + scene.TTL)
    self.rx.accept(packet, self.now - 1.)
    self.assertFalse(self.path.exists())

  def test_replay_expiry_and_clear(self):
    self.rx.accept(self.pack(self.points), self.now)
    self.rx.accept(self.pack([]), self.now)
    self.assertEqual(scene.read_scene(self.path), self.points)
    with patch.object(scene.time, 'monotonic', return_value=self.now+scene.TTL):
      self.assertFalse(scene.read_scene(self.path))
    self.rx.pending[16] = self.now-.1, self.key
    self.rx.accept(self.pack([], 16), self.now)
    self.assertEqual(scene.read_scene(self.path), self.points)
    self.rx.pending[18] = self.now+.1, self.key
    self.rx.accept(self.pack([], 18), self.now+.1)
    self.assertEqual(json.loads(self.path.read_text())[1:], [18, []])

  def test_local_socket_and_disconnect(self):
    data = dict(vehicle_network_address='127.0.0.1', cameras=dict(road=dict(frame=17, capture_time=self.now)))
    self.rx.update(data, True, self.now)
    self.assertNotIn('mac_scene_v1', data)
    with patch.object(scene, 'NETWORKS', [scene.ipaddress.ip_network('127.0.0.0/8')]):
      self.rx.update(data, True, self.now)
      port, key = data['mac_scene_v1']
      self.key = bytes.fromhex(key)
      with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.sendto(self.pack(self.points), ('127.0.0.1', port))
      self.rx.update(data, True, self.now+.1)
      self.assertEqual(scene.read_scene(self.path), self.points)
      self.rx.update(data, False, self.now+.2)
      self.assertFalse(self.path.exists())
      self.assertIsNone(self.rx.sock)

  def test_preserve_96k_budget(self):
    payload = dict(events={}, steering_source='PX', cameras={'road_hd': ''})
    payload['cameras']['road_hd'] = 'a' * (96 * 1024 - len(encode_snapshot(payload)))
    self.assertEqual(json.loads(encode_snapshot(dict(payload, mac_scene_v1=[55000, 'a'*64]))), payload)

  def test_both_views_and_duplicate_lead(self):
    rl = Mock()
    world = NS(scene_shift_x_m=1., vehicles=[None, NS(center=NS(x=-1.), longitudinal_m=21.)])
    with patch.object(draw, 'read_scene', return_value=self.points):
      draw.draw_world(rl, world, object(), lambda f, s: f/2)
      rl.draw_cube.assert_not_called()
      rl.draw_sphere.assert_called_once()
      rl.Vector3.assert_any_call(2., 4., 1.55)
      draw.draw_inset(rl, NS(x=0, y=0, width=476, height=240), object())
      self.assertEqual(rl.draw_text_ex.call_args.args[1], 'M4  3D   2')
    with patch.object(draw, 'read_scene', return_value=[[k, 2, 24] for k in scene.KINDS]):
      draw.draw_world(rl, world, object(), lambda f, s: f/2)
      self.assertTrue(rl.draw_cube.called)
      draw.draw_inset(rl, NS(x=0, y=0, width=476, height=240), object())
