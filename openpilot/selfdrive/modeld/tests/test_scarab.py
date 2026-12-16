import ast
import hashlib
import os
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from openpilot.selfdrive.modeld.tests.test_action_curvature import action_functions as action_functions


MODELD = Path(__file__).resolve().parents[1]
ONNX = MODELD / 'models/scarab.onnx'


def test_pinned_scarab_weights_and_state_contract():
  from openpilot.selfdrive.modeld.get_model_metadata import make_metadata_dict
  with ONNX.open('rb') as stream:
    assert hashlib.file_digest(stream, 'sha256').hexdigest() == '962396e7909556af6a9c7bfb7ad6db01a8d2c8da0760379eb71efda004cb3548'
  meta = make_metadata_dict(ONNX)
  assert meta['input_shapes']['new_img'] == (2, 6, 128, 256)
  assert meta['output_shapes']['outputs'] == (1, 2580)
  for name in ('state_img_q', 'state_desire_q', 'state_feat_q'):
    assert meta['output_shapes'][f'next_{name}'] == meta['input_shapes'][name]


@pytest.mark.parametrize('jetlink', [False, True])
def test_scarab_failure_skips_failed_frame_and_keeps_external_join(jetlink):
  tree = ast.parse((MODELD / 'modeld.py').read_text())
  handler = next(n for n in ast.walk(tree) if isinstance(n, ast.ExceptHandler)
                 and isinstance(n.type, ast.Name) and n.type.id == 'ScarabInferenceError')
  loop = ast.parse('for frame in [40, 41]:\n if frame == 40: pass\n published.append(frame)').body[0]
  loop.body[0].body = handler.body
  original, legacy = object(), object()
  wrapper = SimpleNamespace(small=original, small_runs=8)
  scope = {'small_model': original, 'model': wrapper if jetlink else original, 'ModelState': lambda *args: legacy,
           'vipc_client_main': SimpleNamespace(width=1344, height=760), 'cloudlog': SimpleNamespace(exception=lambda msg: None),
           'meta_main': SimpleNamespace(frame_id=40), 'published': []}
  exec(compile(ast.fix_missing_locations(ast.Module(body=[loop], type_ignores=[])), '<local fallback>', 'exec'), scope)
  assert scope['published'] == [41] and scope['last_vipc_frame_id'] == 40
  assert scope['small_model'] is legacy and not scope['internal_needs_reset'] and scope['run_count'] == 0
  assert scope['model'] is (wrapper if jetlink else legacy)
  if jetlink:
    assert wrapper.small is legacy and wrapper.small_runs == 0


@pytest.mark.parametrize('resolution', [(1344, 760), (1928, 1208)])
def test_compiled_scarab_camera_sequence_against_onnx(resolution, action_functions):
  # Set SCARAB_COMPILED to a CPU-compiled modeld artifact to run on a GPU-less builder.
  compiled = os.getenv('SCARAB_COMPILED')
  if compiled is None:
    pytest.skip('CPU modeld artifact required for compiler parity test')
  import onnxruntime as ort
  from tinygrad import Tensor
  from openpilot.common.file_chunker import open_file_chunked
  from openpilot.selfdrive.modeld import compile_modeld, helpers
  from openpilot.selfdrive.modeld.constants import ModelConstants, Plan
  from openpilot.selfdrive.modeld.parse_model_outputs import Parser
  from openpilot.system.camerad.cameras.nv12_info import get_nv12_info
  # Execute the modeld class without starting VisionIPC. Only camera transport and device selection are substituted.
  tree = ast.parse((MODELD / 'modeld.py').read_text())
  classes = [n for n in tree.body if isinstance(n, ast.ClassDef) and n.name in ('ModelState', 'ScarabInferenceError')]
  ns = dict(vars(compile_modeld), np=np, VisionBuf=object, Tensor=Tensor, ModelConstants=ModelConstants, Parser=Parser,
            get_nv12_info=get_nv12_info, get_tg_input_devices=lambda *_: {'WARP_DEV': 'CPU', 'QUEUE_DEV': 'CPU'},
            load_oob=helpers.load_oob, open_file_chunked=open_file_chunked, SCARAB_PKL=Path(compiled),
            PROCESS_NAME='modeld', SEND_RAW_PRED=False)
  exec(compile(ast.Module(body=classes, type_ignores=[]), 'modeld.py', 'exec'), ns)
  native = ns['ModelState'](*resolution, False, Path(compiled), enable_shadow=False)
  options = ort.SessionOptions()
  options.intra_op_num_threads = 2
  reference = ort.InferenceSession(str(ONNX), options, providers=['CPUExecutionProvider'])
  shapes = native.input_shapes

  def initial_states():
    return {name: np.zeros(shapes[name], np.uint8 if name == 'state_img_q' else np.float32) for name in compile_modeld.SCARAB_STATES}

  stride, y_height, uv_height, size = get_nv12_info(*resolution)
  def camera(y, u, v):
    buf = np.zeros(size, np.uint8)
    start = stride * y_height
    buf[:start] = y
    buf[start:start + stride * uv_height].reshape(-1, 2)[:] = (u, v)
    return SimpleNamespace(data=buf)

  transforms = {name: np.eye(3, dtype=np.float32) for name in ('img', 'big_img')}
  states = initial_states()
  for frame in (0, 1, 2, 0):
    if frame == 0:
      native.reset()
      states = initial_states()
      last_desire = np.zeros(8, np.float32)
    desire = np.eye(8, dtype=np.float32)[2 + min(frame, 1)]
    traffic = np.array([[1, 0]], np.float32)
    delay = np.array([[.35, .5]], np.float32)
    inputs = {'desire_pulse': desire.copy(), 'traffic_convention': traffic, 'action_t': delay}
    colors = ((32 + 25 * frame, 91, 155), (172 - 20 * frame, 143, 89))
    bufs = {name: camera(*color) for name, color in zip(transforms, colors, strict=True)}
    if frame == 1:
      assert native.run(bufs, transforms, inputs, True) is None
      np.testing.assert_array_equal(native.prev_desire, last_desire)
    actual = native.run(bufs, transforms, inputs, False)
    warped = np.stack([np.broadcast_to(np.uint8([y, y, y, y, u, v])[:, None, None], (6, 128, 256)) for y, u, v in colors])
    feed = dict(states, new_img=warped, desire=np.maximum(desire - last_desire, 0), traffic_convention=traffic, action_t=delay)
    output_names = [out.name for out in reference.get_outputs()]
    ref = dict(zip(output_names, reference.run(output_names, feed), strict=True))
    last_desire = desire
    parsed = Parser().parse_outputs({k: ref['outputs'][:, part] for k, part in native.output_slices.items()})
    for name in ('action', 'plan', 'lead', 'lead_prob', 'desire_state'):
      assert np.isfinite(actual[name]).all()
      np.testing.assert_allclose(actual[name], parsed[name], rtol=.015, atol=.03, err_msg=name)
    previous = SimpleNamespace(desiredCurvature=0., desiredAcceleration=0., desiredVelocity=12.)
    action = action_functions.get_action_from_model(actual, previous, .35, .5, 15., 0., .05)
    ref_speed = np.max(parsed['plan'][0, :, Plan.VELOCITY][:, 0])
    assert action.desiredVelocity == pytest.approx(action_functions.smooth_value(ref_speed, 12., .3), abs=.015)
    for name in states:
      states[name] = ref[f'next_{name}']
      array = native.input_queues[name].numpy()
      if name == 'state_feat_q':
        np.testing.assert_allclose(array, states[name], rtol=.015, atol=.01)
      else:
        np.testing.assert_array_equal(array, states[name])
