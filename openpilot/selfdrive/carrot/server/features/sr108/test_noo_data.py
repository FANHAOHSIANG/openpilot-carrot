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
from .guidance import Plan, TURN
from .live import Fix, Observer
from .noo import Replay, n16_spec
from .noo_replay import CachedRoads, run
from .offline_route import OfflineRouter, STYLES
from .test_noo import fixture, road_file
from .valhalla_tiles import ValhallaRenderer


def selected_frame(plan, renderer):
  # Position on an actual Taiwan route immediately before a V2-compatible turn.
  selected = Plan(plan)
  for step in plan['steps'][1:-1]:
    if (step['type'], step['modifier']) not in TURN:
      continue
    index = step['at']-1
    if selected.metres[index+1] - selected.metres[index] < 2:
      continue
    data = dict(selected.fields(index, 0., 1, 1), deadline=6., progress=[index, 0.],
                token=selected.token, plan=selected.geometry)
    fix = Fix(plan['path'][index], 4.8, 4., 0., 0.)
    info, tensors = Observer(renderer).frame(data, fix, 5.)
    if info['status'] == 'paired' and info['n16_command'] is not None:
      print('Taiwan V2 + simulated GPS', info)
      return dict(command=info['n16_command'], map_valid=True), tensors
  raise AssertionError('No matched Taiwan V2 maneuver')


class TestData(unittest.TestCase):
  @unittest.skipUnless(os.getenv('SR108_TEST_DATA'), 'Taiwan data required')
  def test_hsinchu(self):
    with closing(OfflineRouter(Path(os.environ['SR108_TEST_DATA']))) as router:
      renderer = ValhallaRenderer(Path(os.environ['SR108_TEST_DATA']))
      for style in STYLES:
        plan = directions(router, [[120.968, 24.804], [121.04039, 24.80749]], None, style)
        selected_frame(plan, renderer)
        frames = list(run(plan, renderer))
        codes = sorted({f['command'] for f in frames if f.get('command') is not None})
        print(style, plan['distance'], 'm', len(frames), 'samples, codes', codes)
        self.assertTrue(codes)
        self.assertEqual(frames[-1]['status'], 'arrived')
        count = sum(f['map_valid'] for f in frames)
        print(style, count, 'paired Taiwan maps')
        self.assertGreater(count, .9 * len(frames))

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
      samples = [route.frame(plan['path'][i], i, i) for i in (0, 3)]
      if os.getenv('SR108_TEST_DATA'):
        root = Path(os.environ['SR108_TEST_DATA'])
        with closing(OfflineRouter(root)) as router:
          actual = directions(router, [[120.968, 24.804], [121.04039, 24.80749]], None, 'fast')
        taiwan = Replay(actual, 2, ValhallaRenderer(root))
        samples.append(taiwan.frame(actual['path'][0], 0, 0))
        samples.append(selected_frame(actual, ValhallaRenderer(root)))
        print('Added Hsinchu road graph and maneuver')
      for info, tensors in samples:
        self.assertTrue(info['map_valid'])
        for key in ('nav_map', 'navigation'):
          inputs[key][:] = tensors[key]
        outputs = dict(zip([a.name for a in session.get_outputs()], session.run(None, inputs), strict=True))
        self.assertTrue(all(np.isfinite(value).all() for value in outputs.values()))
        for name, advanced in spec.state_pairs.items():
          inputs[name] = outputs[advanced]
        print('Synthetic camera, command', info['command'], 'finite output', outputs['outputs'].shape)
