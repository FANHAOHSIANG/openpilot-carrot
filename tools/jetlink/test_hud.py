import base64
import json
from pathlib import Path
import sys
from types import SimpleNamespace

import numpy as np

sys.path.insert(0, str(Path(__file__).parent))
import hud_protocol as p
from hud_camera import preview_nv12, WIDTH, HEIGHT


def test_preview_preserves_full_camera_field_and_uv_order():
  width, height, stride = WIDTH * 2, HEIGHT * 2, WIDTH * 2 + 16
  y = np.arange(height * stride, dtype=np.uint8).reshape(height, stride)
  uv = np.zeros((height // 2, stride), np.uint8)
  uv[:, 0::2] = 71
  uv[:, 1::2] = 183
  frame = SimpleNamespace(width=width, height=height, stride=stride, uv_offset=height * stride,
                          data=y.tobytes() + uv.tobytes() + b'padding beyond NV12 planes')
  out = np.frombuffer(preview_nv12(frame), np.uint8)
  np.testing.assert_array_equal(out[:WIDTH * HEIGHT].reshape(HEIGHT, WIDTH), y[::2, :width:2])
  assert np.all(out[WIDTH * HEIGHT::2] == 71)
  assert np.all(out[WIDTH * HEIGHT + 1::2] == 183)


def test_stale_and_oversized_display_data_are_not_shown(tmp_path, monkeypatch):
  path = tmp_path / 'hud'
  monkeypatch.setattr(p, 'HUD_PACKET', path)
  monkeypatch.setattr(p.time, 'monotonic', lambda: 10.)
  for data in (p.HEADER.pack(9.) + b'{"version":1}', b'x' * (p.MAX_HUD_BYTES + 20), b'bad'):
    path.write_bytes(data)
    monkeypatch.setattr(p, '_next_snapshot_read', 0.)
    assert p.read_snapshot() is None
  path.write_bytes(p.HEADER.pack(9.9) + json.dumps({'version':1, 'params':{}}).encode())
  monkeypatch.setattr(p, '_next_snapshot_read', 0.)
  assert p.read_snapshot()[1]['version'] == 1


def test_publisher_does_not_replay_stale_or_duplicate_snapshots(tmp_path, monkeypatch):
  publisher = object.__new__(p.Publisher)
  publisher.path = tmp_path / 'publisher'
  publisher.last_sent = 0.
  monkeypatch.setattr(p.time, 'monotonic', lambda: 10.)
  assert publisher.packet() is None
  publisher.path.write_bytes(p.HEADER.pack(9.9) + b'latest')
  assert publisher.packet() == b'latest'
  assert publisher.packet() is None
  publisher.path.write_bytes(p.HEADER.pack(8.) + b'stale')
  assert publisher.packet() is None
  publisher.path.write_bytes(p.HEADER.pack(9.99) + b'x' * (96 * 1024 + 1))
  assert publisher.packet() is None


def test_remote_gps_forwards_only_fix_and_clears_on_loss(monkeypatch):
  from openpilot.cereal import log
  import hud
  key = 'gpsLocationExternal'
  event = log.Event.new_message(gpsLocationExternal={'hasFix': True, 'latitude': 37., 'longitude': 127., 'speed': 12.})

  class Source:
    updated = dict.fromkeys(p.SERVICES, False)
    logMonoTime = {key: 123}
    valid = {key: True}

    def __getitem__(self, name):
      return getattr(event, name)

  builder = object.__new__(p.SnapshotBuilder)
  builder.sm, builder.cached = Source(), {}
  builder.sm.updated[key] = True
  builder._update_events(log)
  record = dict(events=builder.cached, sent=10., valid={key: True}, alive={key: True}, mono={key: 123}, received={key: 10.})
  monkeypatch.setattr(hud, 'read_snapshot', lambda: (11., record))
  remote = hud.RemoteSubMaster([key])
  remote.update()
  assert remote.alive[key] and remote.valid[key] and remote[key].hasFix
  assert remote[key].latitude == remote[key].longitude == remote[key].speed == 0
  monkeypatch.setattr(hud, 'read_snapshot', lambda: None)
  remote.update()
  assert not remote.alive[key] and not remote.valid[key]


def test_optional_gps_never_displaces_dm_or_video():
  key = 'gpsLocationExternal'
  data = dict(events={key: 'x' * 250}, received={key: 10.}, mono={key: 123}, alive={key: True}, valid={key: True},
              cameras={'road': 'x' * (96 * 1024 - 230)}, dm_eyes=[.1, 'DM FACE', 0, 0, 1, 1])
  sent = json.loads(p.encode_snapshot(data))
  assert sent['cameras'] == data['cameras'] and sent['dm_eyes'] == data['dm_eyes']
  for field in ('events', 'received', 'mono', 'alive', 'valid'):
    assert key in data[field] and key not in sent[field]


def test_snapshot_sends_fresh_instrument_sign_after_updating_submaster(monkeypatch):
  from openpilot.cereal import car
  import hud_signal
  from openpilot.common import indicator_display, jetlink_status

  cs = car.CarState.new_message(canValid=True, speedLimitClusterKph=80)
  clock = [10.]

  class SubMaster(dict):
    def update(self, _timeout):
      clock[0] += .002
      if self.updated['carState']:
        self.recv_time['carState'] = clock[0]

  sm = SubMaster(carState=cs)
  sm.valid = {'carState': True}
  sm.alive = {'carState': True}
  sm.updated = {'carState': True}
  sm.logMonoTime = {'carState': int(clock[0] * 1e9)}
  sm.recv_time = {}
  builder = object.__new__(p.SnapshotBuilder)
  builder.sm = sm
  flags = {'IsOnroad': True, 'IsOffroad': False}
  builder.params = SimpleNamespace(get_bool=flags.__getitem__)
  builder.mac_display = builder.jetson_display = False
  scenes = []
  builder.mac_scene = SimpleNamespace(update=lambda record, active, now: scenes.append(active))
  builder.cached = {}
  builder.settings = {}
  builder.host_release = builder.nav_map = None
  builder.network = SimpleNamespace(address=lambda: '')
  builder.camera_previews = dict
  builder.next_send = 0.
  builder.next_params = 20.
  monkeypatch.setattr(p, 'SERVICES', ('carState',))
  monkeypatch.setattr(p.time, 'monotonic', lambda: clock[0])
  monkeypatch.setattr(jetlink_status, 'badge', lambda: None)
  monkeypatch.setattr(hud_signal, 'signal_packet', lambda _now: {})
  monkeypatch.setattr(indicator_display, 'current', lambda: {})

  def snapshot():
    clock[0] += .2
    return json.loads(builder.packet())

  fresh = snapshot()
  assert fresh['cluster_speed_limit_kph'] == 80
  assert fresh['mac_settings_parked'] is False
  assert fresh['steering_source'] == '--'
  assert scenes == [False]
  flags.update(IsOffroad=True, IsOnroad=False)
  assert snapshot()['mac_settings_parked'] is True
  sm.updated['carState'] = False
  clock[0] += .6
  assert 'cluster_speed_limit_kph' not in snapshot()
  sm.updated['carState'] = True
  sm.valid['carState'] = False
  assert 'cluster_speed_limit_kph' not in snapshot()


def test_independent_hud_preferences_are_display_only_allowlist():
  assert {"ClusterMacHudEnabled", "ClusterMacHudLanguage", "ClusterMacHudWarp",
          "ClusterHudMotionLevel", "ClusterHudMotionAccel"} <= set(p.PARAMS)
  assert not {"ClusterHudLanguage", "ClusterHudIndicatorInfo"} & set(p.PARAMS)
  assert len(p.PARAMS) == len(set(p.PARAMS))


def test_warp_threshold_keys_use_only_existing_display_params():
  keys = {'ClusterMacHudWarpStyle', 'ClusterMacHudWarpThresholdSource',
          'ClusterMacHudWarpOnAccel', 'ClusterMacHudWarpOffAccel', 'ClusterMacHudWarpDwellMs'}
  assert keys <= set(p.PARAMS)
  assert len(p.PARAMS) == len(set(p.PARAMS))
  assert p.HUD_MESSAGE == 0x4000
  assert p.HUD_CAPABILITY == 'carrot_hud_v1'
  assert p.MAX_HUD_BYTES == 512 * 1024


def test_eyes_only_for_connected_jetson_panel_in_fresh_drive(monkeypatch):
  from openpilot.selfdrive.carrot.cluster import usb_dm

  class Stream(dict):
    pass

  marker = (.3, "DM FACE", 0, 0, .9, .9)
  calls = []
  def source():
    calls.append("created")
    return SimpleNamespace(sample=lambda: marker)

  monkeypatch.setattr(usb_dm, 'EyeSource', source)
  builder = object.__new__(p.SnapshotBuilder)
  sm = builder.sm = Stream(carState=SimpleNamespace(gearShifter='drive'))
  sm.valid, sm.alive, sm.recv_time = {'carState': True}, {'carState': True}, {'carState': 10.}
  flags = {'IsOnroad': True}
  builder.params = SimpleNamespace(get_bool=flags.__getitem__)
  builder.jetson_display = False
  assert builder._drive_eyes(10.) is None
  builder.jetson_display = True
  for gear in ('park', 'reverse', 'neutral'):
    sm['carState'].gearShifter = gear
    assert builder._drive_eyes(10.) is None
  sm['carState'].gearShifter = 'drive'
  for field, key in ((sm.alive, 'carState'), (sm.valid, 'carState'), (flags, 'IsOnroad')):
    field[key] = False
    assert builder._drive_eyes(10.) is None
    field[key] = True
  assert builder._drive_eyes(9.) is None and builder._drive_eyes(10.5) is None
  assert calls == []
  assert builder._drive_eyes(10.1) == builder._drive_eyes(10.2) == marker
  assert calls == ['created']
  builder.jetson_display = False
  assert builder._drive_eyes(10.3) is None and builder.eyes is None


def test_optional_eyes_never_evict_mac_or_navigation_data():
  record = {'formosa_v2': {'road': [1]}, 'mac_scene_v1': [2], 'steering_source': 'PX',
            'nav_map_preview': 'test', 'events': {'navRoute': ''}}
  record['events']['navRoute'] = 'a' * (96 * 1024 - len(p.encode_snapshot(record)))
  expected = p.encode_snapshot(record)
  packet = dict(record, dm_eyes=[.3, 'DM FACE', 0, 0, .9, .9])
  assert p.encode_snapshot(packet) == expected and len(expected) == 96 * 1024
  assert 'dm_eyes' in packet


def test_jetson_speed_camera_age_is_relative_to_the_source_clock(monkeypatch):
  from openpilot.cereal import log
  import hud
  key = 'carrotNavi'
  event = log.Event.new_message(carrotNavi=dict(connected=True, speed=dict(
    meta=dict(present=True, receivedMonoTimeNanos=98_000_000_000), sdiPresent=True,
    sdiType=1, sdiSpeedLimitKph=90, sdiDistanceM=350)))
  data = dict(events={key: base64.b64encode(event.to_bytes())}, sent=100., mono={key: 1},
              alive={key: True}, valid={key: True}, received={key: 100.})
  remote = hud.RemoteSubMaster([key])
  for received in (40., 240.):
    monkeypatch.setattr(hud, 'read_snapshot', lambda: (received, data))
    data['mono'][key] += 1
    remote.update()
    speed = remote[key].speed
    assert speed.meta.present and speed.meta.receivedMonoTimeNanos == (received - 2.) * 1e9
    assert speed.sdiSpeedLimitKph == 90 and speed.sdiDistanceM == 350


def test_jetson_speed_camera_does_not_refresh_stale_invalid_or_future_data(monkeypatch):
  from openpilot.cereal import log
  import hud

  key = 'carrotNavi'
  remote = hud.RemoteSubMaster([key])
  record = dict(sent=100., mono={key: 0}, alive={key: True}, valid={key: True}, received={key: 100.})
  for sequence, (source_ns, received, expected_ns) in enumerate((
      (0, 11., None), (101_000_000_000, 12., None), (1_000_000_000, 13., None),
      (98_000_000_000, 14., 12_000_000_000), (98_000_000_000, 15., 12_000_000_000),
  ), 1):
    event = log.Event.new_message(carrotNavi=dict(generation=sequence, connected=True, speed=dict(
      meta=dict(present=True, receivedMonoTimeNanos=source_ns))))
    record['events'] = {key: base64.b64encode(event.to_bytes())}
    record['mono'][key] = sequence
    if sequence == 5:
      record['sent'] += 1.
    monkeypatch.setattr(hud, 'read_snapshot', lambda: (received, record))
    remote.update()
    meta = remote[key].speed.meta
    assert meta.present == (expected_ns is not None)
    if meta.present:
      assert meta.receivedMonoTimeNanos == expected_ns
