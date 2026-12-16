"""Run the stock, digest-pinned graph with synthetic input. No device or live feeds."""
import base64
import hashlib
from pathlib import Path
import pickle
from types import SimpleNamespace

import numpy as np
import pytest

from openpilot.selfdrive.modeld import model_observer as observer
from openpilot.selfdrive.modeld.parse_model_outputs import Parser
from openpilot.sunnypilot.modeld_v2.tw_runtime import CameraSampler, startup_transforms
from openpilot.system.camerad.cameras.nv12_info import get_nv12_info


@pytest.fixture(scope='module')
def graph():
  ort = pytest.importorskip('onnxruntime')
  path = Path(__file__).parents[1] / 'models/driving_supercombo.onnx'
  with path.open('rb') as f:
    assert hashlib.file_digest(f, 'sha256').hexdigest() == 'f73a9e535523d5e9acb9e642c64e33d631825dc8ba74123757d107cedd047bb5'
  options = ort.SessionOptions()
  options.intra_op_num_threads, options.inter_op_num_threads = 2, 1
  session = ort.InferenceSession(str(path), options, providers=['CPUExecutionProvider'])
  meta = session.get_modelmeta().custom_metadata_map
  return session, pickle.loads(base64.b64decode(meta['output_slices']))


class CPU:
  def __init__(self, graph, size):
    self.session, self.slices = graph
    self.camera = CameraSampler(*size, view='stock')
    self.frames = {k: np.zeros((5, 6, 128, 256), np.uint8) for k in ('img', 'big_img')}
    self.features, self.prev = np.zeros((96, 512), np.float16), np.zeros(512, np.float16)
    self.desire = np.zeros((100, 8), np.float16)
    self.parser = Parser()

  def run(self, frames, transforms, inputs, prepare_only):
    assert not prepare_only
    warped = self.camera.sample({k: v.data for k, v in frames.items()}, transforms)
    feed = {}
    for k, buf in self.frames.items():
      buf[:-1] = buf[1:]
      buf[-1] = warped[k]
      feed[k] = buf[::4].reshape(1, 12, 128, 256)
    self.desire[:-1] = self.desire[1:]
    self.desire[-1] = inputs['desire_pulse']
    self.features[:-1] = self.features[1:]
    self.features[-1] = self.prev
    feed['features_buffer'] = self.features[::4][None]
    feed['desire_pulse'] = self.desire.reshape(-1, 4, 8).max(axis=1)[None]
    for k in ('action_t', 'traffic_convention'):
      feed[k] = inputs[k][None].astype(np.float16)
    raw, = self.session.run(None, feed)
    assert raw.shape == (1, 2576) and np.isfinite(raw).all()
    self.prev[:] = raw[0, self.slices['hidden_state']]
    result = self.parser.parse_outputs({k: raw[:, v].astype(np.float32) for k, v in self.slices.items()})
    for key, shape in dict(plan=(1, 33, 15), lane_lines=(1, 4, 33, 2), road_edges=(1, 2, 33, 2),
                           lead=(1, 3, 6, 4), hidden_state=(1, 512)).items():
      assert result[key].shape == shape
    assert all(np.isfinite(v).all() for v in result.values())
    return result


@pytest.mark.parametrize('size', [(1344, 760), (1928, 1208)])
@pytest.mark.parametrize('usb', [False, True])
def test_real_cd210_observation_and_missing_n16(graph, tmp_path, monkeypatch, usb, size):
  monkeypatch.setenv('CARROT_BIG_MODEL_DIR', str(tmp_path))
  create = observer.create
  monkeypatch.setattr(observer, 'create', lambda k, w, h: CPU(graph, (w, h)) if k == 'cd210' else create(k, w, h))
  observer.choices.freeze_boot()
  profile = observer.choices.selection(True)
  assert profile == dict(small='cd210', large='n16', primary='auto')
  result = observer.observe(profile, lambda: True, usb, size)
  assert result['passed'] and result['id'] == 'cd210' and len(result['ms']) == 3
  assert result['failures'] == ([{'id': 'n16', 'error': 'ValueError'}] if usb else [])


@pytest.mark.parametrize('size', [(1344, 760), (1928, 1208)])
def test_real_cd210_changing_frames(graph, size):
  inputs = {'desire_pulse': np.zeros(8, np.float32), 'action_t': np.array([.3, .875], np.float32),
            'traffic_convention': np.array([1., 0.], np.float32)}
  width, height = size
  stride, _, _, length = get_nv12_info(*size)
  tf = startup_transforms(size)
  frames = {k: SimpleNamespace(data=np.full(length, 128, dtype=np.uint8)) for k in tf}
  runner = CPU(graph, size)
  x, y = np.arange(width)[None, :] // 4, np.arange(height)[:, None] // 4
  plans = set()
  for tick in range(10):
    for i, key in enumerate(tf):
      image = frames[key].data[:stride * height].reshape(height, stride)
      image[:, :width] = ((x + 5 * tick + 2 * i) ^ (y + 2 * tick)) % 210 + 16
    plans.add(runner.run(frames, tf, inputs, False)['plan'].tobytes())
  assert len(plans) == 10
