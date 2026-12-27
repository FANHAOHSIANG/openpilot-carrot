"""Optional isolated integration checks. No inference on the car."""
from contextlib import closing
import hashlib
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np

from openpilot.selfdrive.navigation.renderer import MapRenderer
from . import directions
from .noo import Replay, n16_spec
from .noo_replay import CachedRoads, run
from .offline_route import OfflineRouter, STYLES
from .test_noo import fixture, road_file


class TestData(unittest.TestCase):
  @unittest.skipUnless(os.getenv('SR108_TEST_DATA'), 'Taiwan data required')
  def test_hsinchu(self):
    with closing(OfflineRouter(Path(os.environ['SR108_TEST_DATA']))) as router:
      for style in STYLES:
        plan = directions(router, [[120.968, 24.804], [121.04039, 24.80749]], None, style)
        frames = list(run(plan, None))
        codes = sorted({f['command'] for f in frames if f.get('command') is not None})
        print(style, plan['distance'], 'm', len(frames), 'samples, codes', codes)
        self.assertTrue(codes)
        self.assertEqual(frames[-1]['status'], 'arrived')
        self.assertFalse(any(f['map_valid'] for f in frames))

  @unittest.skipUnless(os.getenv('N16_TEST_ONNX'), 'N16 ONNX required')
  def test_graph_cpu(self):
    import onnxruntime as ort
    path = Path(os.environ['N16_TEST_ONNX'])
    spec = n16_spec()
    self.assertEqual(path.stat().st_size, spec.nbytes)
    with path.open('rb') as stream:
      self.assertEqual(hashlib.file_digest(stream, 'sha256').hexdigest(), spec.sha256)
    options = ort.SessionOptions()
    options.intra_op_num_threads = 2
    session = ort.InferenceSession(str(path), sess_options=options, providers=['CPUExecutionProvider'])
    self.assertEqual({a.name: tuple(a.shape) for a in session.get_inputs()}, spec.input_shapes)
    self.assertEqual({a.name: tuple(a.shape) for a in session.get_outputs()}, spec.output_shapes)
    types = {'tensor(float)': np.float32, 'tensor(float16)': np.float16, 'tensor(uint8)': np.uint8}
    inputs = {a.name: np.zeros(a.shape, types[a.type]) for a in session.get_inputs()}
    with TemporaryDirectory() as temp:
      road_file(Path(temp))
      plan = fixture()
      route = Replay(plan, 1, MapRenderer(CachedRoads(Path(temp))))
      for i in (0, 3):
        info, tensors = route.frame(plan['path'][i], i, i)
        self.assertTrue(info['map_valid'])
        for key in ('nav_map', 'navigation'):
          inputs[key][:] = tensors[key]
        outputs = dict(zip([a.name for a in session.get_outputs()], session.run(None, inputs), strict=True))
        self.assertTrue(all(np.isfinite(value).all() for value in outputs.values()))
        for name, advanced in spec.state_pairs.items():
          inputs[name] = outputs[advanced]
        print('Synthetic frame, command', info['command'], 'finite output', outputs['outputs'].shape)
