"""CI-only. Real pinned stock graph plus two explicitly synthetic ONNX test fixtures."""
import json
from pathlib import Path
import sys
import tempfile

import numpy as np
import onnx
from onnx import helper as H, TensorProto as T
import onnxruntime as ort

import mac_noo_v8 as m
from mac_noo_link import loopback
from jetlink.server.backends.ort import OrtBackend


def fixture(kind, spec, device):
  # Constant outputs exercise the ORT adapter and policy plumbing, not driving quality.
  if kind == 'turn':
    inputs = {k: spec.input_shapes[k] for k in (*m.TAPS, 'desire', 'traffic_convention', 'action_t')}
    inputs.update(nav_map=(1, 1, 256, 256), navigation=(1, 47), stock_outputs=(1, spec.output_nelem),
                  view_39=(1, 16384), state_map_features_q=(1, 4), state_navigation_features_q=(1, 4))
    outputs = {'lateral_values': (1, 166), 'steering_candidate': (1, 1),
               'next_state_map_features_q': (1, 4), 'next_state_navigation_features_q': (1, 4)}
  else:
    inputs = {'plan_row': (1, 1412), 'navigation': (1, 47)}
    outputs = {'delta_y': (1, 33)}
  def tensors(fields):
    return [H.make_tensor_value_info(k, T.UINT8 if k == 'nav_map' else T.FLOAT, list(v)) for k, v in fields.items()]
  nodes = [H.make_node('Constant', [], [key], value=onnx.numpy_helper.from_array(np.zeros(shape, np.float32)))
           for key, shape in outputs.items()]
  graph = H.make_graph(nodes, 'adapter_test_only', tensors(inputs), tensors(outputs))
  model = H.make_model(graph, opset_imports=[H.make_opsetid('', 17)], ir_version=9)
  onnx.checker.check_model(model)
  if device == 'coreml':
    return m.Head(m.ort_session(model.SerializeToString()), kind, spec)
  opts = ort.SessionOptions()
  opts.intra_op_num_threads = 1
  session = ort.InferenceSession(model.SerializeToString(), opts, providers=['CPUExecutionProvider'])
  return m.Head(session, kind, spec)


def check(path):
  spec = m.pinned_spec()
  m.verify_model_metadata(path, spec)
  device = 'coreml' if sys.platform == 'darwin' else 'cpu'
  backend = OrtBackend(device=device)
  with tempfile.TemporaryDirectory() as tmp:
    artifact = Path(tmp) / 'test.ortcache'
    backend.build(path, artifact)
    engine = backend.load(artifact)
    try:
      m.check_engine(engine, spec)
      if device == 'coreml' and (not engine.providers or any('CoreMLExecutionProvider' not in e for e in engine.providers)):
        raise RuntimeError('Missing CoreML provider')
      engine.warm()
      metrics = loopback(spec, m.MacEngine(engine, spec), fixture('turn', spec, device), fixture('curb', spec, device))
      print(json.dumps(dict(stock_sha=spec.sha256, provider=device, synthetic_heads=True, **metrics)))
    finally:
      engine.close()


if __name__ == '__main__':
  check(Path(sys.argv[1]))
