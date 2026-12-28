"""Desktop only. Evaluate the two image-independent branches of the pinned N16 graph.
Never fabricate camera images. Nothing is written to the car or model store.
"""
import hashlib
from pathlib import Path

import numpy as np

from .noo import n16_spec


def extract(path):
  import onnx
  from onnx import helper as h
  spec = n16_spec()
  file = Path(path)
  with file.open('rb') as stream:
    if file.stat().st_size != spec.nbytes or hashlib.file_digest(stream, 'sha256').hexdigest() != spec.sha256:
      raise ValueError('wrong N16 graph')
  graph_source = onnx.load(file, load_external_data=False)
  graph = graph_source.graph
  # In this specific graph these are the two vectors before fusion with image and recurrent state.
  outputs = ['select_15', 'select_16']
  needed = set(outputs)
  keep = []
  for node in reversed(graph.node):
    if needed.intersection(node.output):
      keep.append(node)
      needed.update(node.input)
  inputs = [x for x in graph.input if x.name in needed]
  if {x.name for x in inputs} != {'nav_map', 'navigation'}:
    raise ValueError('unexpected N16 dependency')
  weights = [x for x in graph.initializer if x.name in needed]
  types = {v.name: v for v in graph.value_info}
  results = [types[k] if k in types else h.make_tensor_value_info(k, onnx.TensorProto.FLOAT, None) for k in outputs]
  model = h.make_model(h.make_graph(keep[::-1], 'N16_navigation_only', inputs, results, weights),
                       opset_imports=list(graph_source.opset_import), ir_version=graph_source.ir_version)
  return model.SerializeToString()


class NavigationFeatures:
  def __init__(self, path):
    import onnxruntime as ort
    ort.disable_telemetry_events()
    options = ort.SessionOptions()
    options.intra_op_num_threads = 2
    options.log_severity_level = 3
    self.session = ort.InferenceSession(extract(path), sess_options=options, providers=['CPUExecutionProvider'])

  def run(self, tensors):
    inputs = {}
    for field in self.session.get_inputs():
      x = np.asarray(tensors[field.name], np.float32)
      if x.shape != tuple(field.shape) or not np.isfinite(x).all():
        raise ValueError('invalid N16 input')
      inputs[field.name] = x
    a, b = self.session.run(None, inputs)
    if a.size != 64 or b.size != 64 or not np.isfinite(a).all() or not np.isfinite(b).all():
      raise ValueError('invalid N16 navigation features')
    return a.ravel(), b.ravel()
