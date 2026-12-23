"""Host replay of modeld.main, including pairing, selection, the real decoders and Cap'n Proto publishers."""
from __future__ import annotations

import ast
from pathlib import Path
import threading
import time
from types import SimpleNamespace as NS
from unittest.mock import Mock, call

import numpy as np
import pytest

from openpilot.cereal import log
from openpilot.common import openpilot10_models as op10, sunny_models, swaglog
from openpilot.common.filter_simple import FirstOrderFilter
from openpilot.selfdrive.modeld import driving_contract, fill_model_msg as publisher, openpilot10, sunny_runner
from openpilot.selfdrive.modeld.camera_gap import CameraGapTrace
from openpilot.selfdrive.modeld.camera_sync import FrameMeta
from openpilot.selfdrive.modeld.constants import ModelConstants, Plan
from openpilot.selfdrive.modeld.driving_selection import DrivePlan, set_speed_context
from openpilot.selfdrive.modeld.parallax import policy as parallax
from openpilot.selfdrive.modeld.parse_model_outputs import Parser


def replay_main(**devices):
  # Execute the production loop without importing device-only GPU, Params or IPC bindings.
  root = Path(__file__).parents[1]
  namespace = dict(np=np, time=time, threading=threading, queue_usbgpu_error_tmux=Mock(), log_event=Mock(), log=log, op10=op10, DT_MDL=.05, SIMULATION=False, FirstOrderFilter=FirstOrderFilter,
                   ModelConstants=ModelConstants, Plan=Plan, DrivePlan=DrivePlan, set_speed_context=set_speed_context,
                   CameraGapTrace=CameraGapTrace, FrameMeta=FrameMeta, PublishState=publisher.PublishState,
                   fill_model_msg=publisher.fill_model_msg, fill_driving_model_data=publisher.fill_driving_model_data,
                   fill_pose_msg=publisher.fill_pose_msg, native_indicator=lambda cp: None, parallax=parallax, **devices)
  names = {'main', 'select_vision_streams', 'get_lat_smooth_seconds_dynamic', 'get_action_from_model',
           'get_accel_from_plan', 'get_curvature_from_plan', 'curv_from_psis', 'smooth_value'}
  constants = {'MIN_SPEED', 'LAT_SMOOTH_SECONDS', 'LONG_SMOOTH_SECONDS', 'MIN_LAT_CONTROL_SPEED'}
  for path in (root.parent / 'controls/lib/drive_helpers.py', root / 'helpers.py', root / 'modeld.py'):
    tree = ast.parse(path.read_text(encoding='utf8'))
    tree.body = [n for n in tree.body if (isinstance(n, ast.FunctionDef) and n.name in names) or
                 (isinstance(n, ast.Assign) and any(isinstance(t, ast.Name) and (t.id in constants or t.id.startswith('USBGPU_')) for t in n.targets))]
    for node in tree.body:
      if isinstance(node, ast.FunctionDef) and node.name == 'main':
        # The inert test car has no vehicle-specific lamp interfaces.
        modules = {'opendbc.car.tesla.values', 'opendbc.car.hyundai.values', 'openpilot.selfdrive.car.voice_indicator'}
        node.body = [n for n in node.body if not (isinstance(n, ast.ImportFrom) and n.module in modules)]
    exec(compile(tree, str(path), 'exec'), namespace)
  namespace['main'](demo=True)


class EndOfReplay(Exception):
  pass


class Camera:
  width, height, buffer_len, end = 1344, 760, 1, 5
  available_streams = staticmethod(lambda *args, **kwargs: ('road', 'wide'))

  def __init__(self, service, stream, conflate):
    self.stream = stream
    self.frame_id = -1 if stream == 'road' else 0  # standby warmup consumes one road buffer

  def connect(self, blocking):
    return True

  def recv(self):
    self.frame_id += 1
    if self.frame_id > self.end:
      raise EndOfReplay
    self.timestamp_sof = self.frame_id * 50_000_000
    self.timestamp_eof = self.timestamp_sof + 10_000_000
    return self.stream, self.frame_id


class Subscriptions(dict):
  def __init__(self, services):
    super().__init__(deviceState=NS(deviceType='test'), roadCameraState=NS(frameId=0, sensor='camera'),
                     liveCalibration=NS(rpyCalib=[0., 0., 0.], calStatus=log.LiveCalibrationData.Status.calibrated),
                     carState=NS(vEgo=.1), carControl=NS(latActive=False, actuators=NS(curvature=0.)),
                     driverMonitoringState=NS(isRHD=False), liveDelay=NS(lateralDelay=.2), livePose=None, carrotMan=None, radarState=None)
    self.seen = dict.fromkeys(services, True)
    self.valid = self.alive = dict.fromkeys(services, False)

  def update(self, timeout):
    self['roadCameraState'].frameId += 1
    self.updated = {'liveCalibration': self['roadCameraState'].frameId == 2}


def inert_desire(**kwargs):
  side = NS(lane_width=3., dist_to_edge=1.)
  return NS(**kwargs, desire=0, update=Mock(), lane_change_state=0, lane_change_direction=0, atc_lane_change=False,
            desireLog='', blinker_hold_direction=0, lever_turn=False, auto_turn_signal=0, auto_turn_signal_lane_change=False,
            assistant_lane=NS(signal_id='', signal_route=''), auto_signal_direction=0, auto_signal_request_id=0,
            boundary_indicator=NS(request_direction=0, request_time=0, blocked=0), boundary_indicator_enabled=False,
            model_indicator=NS(active=None, reason='', candidate=None, request_time=0), indicator_journal_time=0,
            manual_turn_indicator_enabled=False, left=side, right=side, lane_change_ll_prob=0.,
            lane_change_available_left=False, lane_change_available_right=False)


def new_message(name):
  msg = log.Event.new_message()
  msg.init(name)
  return msg


@pytest.mark.parametrize('fault', ['shape', 'nan', 'timeout', 'chain'])
def test_selected_publish_then_warm_fallback(monkeypatch, fault):
  frames, events, sent = [], [], {}
  chain = fault == 'chain'
  if chain:
    monkeypatch.setattr(Camera, 'end', 6)
    monkeypatch.setattr(sunny_models, 'model_file', lambda key: NS(is_file=lambda: key == op10.SPRINGBOK))
  profile = dict(primary='auto' if chain else 'internal', small=op10.SCARAB, large=op10.SPRINGBOK)
  monkeypatch.setattr(sunny_models, 'drive_selection', lambda: profile)
  monkeypatch.setattr(sunny_models, 'DriveStatus', lambda: NS(report=lambda *args: events.append(args)))
  monkeypatch.setattr(swaglog, 'cloudlog', Mock())
  monkeypatch.setattr(driving_contract, 'SEND_RAW_PRED', None)
  monkeypatch.setattr(publisher, 'SEND_RAW_PRED', None)

  def run(source, bufs, transforms, inputs, prepare_only):
    frame = bufs['img'][1]
    frames.append((source, frame))
    if frame:
      assert bufs == {'img': ('road', frame), 'big_img': ('wide', frame)}
      assert not prepare_only
      np.testing.assert_allclose(inputs['lateral_control_params'], [.1, .4])
    if source == 'cd210':
      heads = {k: np.zeros((1, v), np.float32) for k, v in openpilot10.HEADS.items() if k != 'action'}
      result = Parser().parse_outputs(heads)
    else:
      if chain and frame in (3, 5):
        raise TimeoutError
      if frame == 3:
        return None  # a delayed frame supplies no publication
      result = openpilot10.decode(Parser(), np.zeros((1, 2580), np.float32), 2580)
      if not chain and frame == 4:
        if fault == 'timeout':
          raise TimeoutError
        if fault == 'shape':
          result['lead_prob'] = np.zeros((1, 2))
        else:
          result['action'][0, 0] = np.nan
    result['plan'][0, :, 3] = 4. if source == op10.SCARAB else 9. if source == op10.SPRINGBOK else 7.
    return result

  def model(source):
    return NS(vision_input_names=('img', 'big_img'), usbgpu=source == op10.SPRINGBOK, signal_shadow=None, reset=Mock(), close=Mock(),
              run=lambda *args: run(source, *args))

  def send(name, msg):
    assert msg.which() == name
    data = getattr(msg, name)
    events.append((name, data.frameId, msg.valid))
    sent[name, data.frameId] = data

  stock, selected = model('cd210'), model(op10.SCARAB)
  big = model(op10.SPRINGBOK)
  worker = Mock(side_effect=[big, selected] if chain else [selected])
  monkeypatch.setattr(sunny_runner, 'SunnyModelState', worker)
  flags = {}
  params = NS(get=lambda *args, **kwargs: True, get_bool=lambda k: flags.get(k, False), get_float=lambda k: 0., put_bool=flags.__setitem__)
  cp = NS(brand='mock', carFingerprint='mock', passive=True, steerActuatorDelay=.2, longitudinalActuatorDelay=.2)
  intrinsics = NS(intrinsics=np.eye(3))
  with pytest.raises(EndOfReplay):
    replay_main(Params=lambda: params, cloudlog=Mock(), usbgpu_present=lambda: chain, usbgpu_compiled_path=None,
                config_realtime_process=Mock(), VisionIpcClient=Camera, VisionStreamType=NS(VISION_STREAM_ROAD='road', VISION_STREAM_WIDE_ROAD='wide'),
                ModelState=Mock(return_value=stock), PubMaster=lambda services: NS(send=send), SubMaster=Subscriptions,
                messaging=NS(new_message=new_message), get_demo_car_params=lambda: cp, get_stopping_speed=lambda p: .05,
                DesireHelper=inert_desire, RuntimeDiagnostics=Mock(), MapInput=lambda: NS(update=lambda *args: {}),
                DEVICE_CAMERAS={('test', 'camera'): NS(fcam=intrinsics, ecam=intrinsics)}, get_warp_matrix=lambda *args: np.eye(3))

  stock.reset.assert_called_once_with()
  selected.close.assert_called_once_with()
  channels = ('modelV2', 'drivingModelData', 'cameraOdometry')
  if chain:
    assert worker.call_args_list == [call(1344, 760, op10.SPRINGBOK), call(1344, 760, op10.SCARAB)]
    big.close.assert_called_once_with()
    assert not flags['UsbGpuLoading'] and not flags['UsbGpuActive'] and flags['UsbGpuStartupFailed']
    assert frames == [('cd210', 0)] * 3 + [(op10.SPRINGBOK, i) for i in (1, 2, 3)] + [(op10.SCARAB, 4), (op10.SCARAB, 5), ('cd210', 6)]
    assert [e for e in events if e[0] in channels] == [(name, f, f != 1) for f in (1, 2, 4, 6) for name in channels]
    assert [e[:2] for e in events if e[0] in ('running', 'fallback')] == [
      ('running', op10.SPRINGBOK), ('fallback', op10.SCARAB), ('fallback', 'cd210')]
    assert [sent['modelV2', f].velocity.x[0] for f in (2, 4, 6)] == [9., 4., 7.]
    return
  worker.assert_called_once_with(1344, 760, op10.SCARAB)
  assert frames == [('cd210', 0)] * 3 + [(op10.SCARAB, i) for i in range(1, 5)] + [('cd210', 5)]
  assert [e for e in events if e[0] in channels] == [(name, f, f != 1) for f in (1, 2, 5) for name in channels]
  assert events.index(('running', op10.SCARAB)) == events.index(('cameraOdometry', 2, True)) + 1
  assert events.index(('fallback', 'cd210', 'selected model unavailable')) == events.index(('cameraOdometry', 5, True)) + 1
  for channel in channels[:2]:
    assert sent[channel, 2].action.shouldStop  # 1.0 extra low-speed stop check with a non-stopping plan
    assert not sent[channel, 5].action.shouldStop
  assert sent['modelV2', 2].velocity.x[0] == 4.
  assert sent['modelV2', 5].velocity.x[0] == 7.
