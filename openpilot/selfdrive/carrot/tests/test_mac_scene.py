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

  def test_lens_identity_and_status(self):
    import sys
    from openpilot.selfdrive.carrot.scene_calibration import lens_data
    class Messages(dict):
      pass
    sm = Messages(deviceState=NS(deviceType="mici"),liveCalibration=NS(calStatus="calibrated", height=[1.4],
      rpyCalib=[0.,0.,0.],wideFromDeviceEuler=[.001,0.,0.]),
      roadCameraState=NS(sensor="os04c10",frameId=53,timestampEof=12300000000),
      wideRoadCameraState=NS(sensor="os04c10",frameId=54,timestampEof=12310000000))
    sm.valid = sm.alive = {k:True for k in sm}
    lens = lambda f: NS(width=1344,height=760,focal_length=f)
    camera = NS(DEVICE_CAMERAS={("mici","os04c10"):NS(fcam=lens(1141.5),ecam=lens(425.25))})
    frame = dict(source_width=1344,source_height=760,frame=53,capture_time=12.3)
    cameras = dict(road=frame,wide=frame.copy())
    with patch.dict(sys.modules,{"openpilot.common.transformations.camera":camera}):
      geometry = lens_data(sm,cameras)
      self.assertEqual(geometry["wide"][2],425.25)
      self.assertEqual(len(geometry["road"]),7)
      cameras["wide"]["source_height"] = 100
      self.assertNotIn("wide",lens_data(sm,cameras))
      sm["liveCalibration"].calStatus = "invalid"
      self.assertFalse(lens_data(sm,cameras))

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

  def test_surface_only_and_budget(self):
    from openpilot.selfdrive.carrot.scene_cells import pack_surface
    packed = pack_surface([(0,9,1), (-1,11,0)], [(1,12,1,1,17,1)])
    for value in ('AA==', 'bad', pack_surface([(0,1,6)], [])):
      self.rx.accept(self.pack({'p': [], 'v': value}),self.now)
      self.assertFalse(self.path.exists())
    self.rx.accept(self.pack({'p': [], 'v': packed}),self.now)
    data = scene.read_scene(self.path)
    self.assertEqual(data.geometry[0], [(0,9,1),(-1,11,0)])
    rl = Mock()
    with patch.object(draw, 'read_scene',return_value=data):
      draw.draw_world(rl, NS(scene_shift_x_m=0.), object(), lambda f,s:f/2.)
      rl.draw_cube_wires.assert_called_once()
      rl.draw_line_3d.assert_called_once()
      draw.draw_inset(rl, NS(x=0,y=0,width=476,height=240),object())
      rl.draw_text_ex.assert_called_once()

  def test_preserve_96k_budget(self):
    payload = dict(events={}, steering_source='PX', cameras={'road_hd': ''})
    payload['cameras']['road_hd'] = 'a' * (96 * 1024 - len(encode_snapshot(payload)))
    self.assertEqual(json.loads(encode_snapshot(dict(payload, mac_scene_v1=[55000, 'a'*64], formosa_v2={'road':[1,2]}))), payload)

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
