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
  def __init__(self, path, *, reference=False):
    if reference:
      # Desktop replay only. Avoid loading the native runtime. Accumulate in
      # FP32 because the reference CPU kernels can overflow in half precision.
      import onnx
      from onnx import TensorProto, numpy_helper
      from onnx.reference import ReferenceEvaluator
      model = onnx.load_from_string(extract(path))
      for node in model.graph.node:
        if node.op_type == 'Cast':
          for attr in node.attribute:
            if attr.name == 'to' and attr.i == TensorProto.FLOAT16:
              attr.i = TensorProto.FLOAT
      for weight in model.graph.initializer:
        if weight.data_type == TensorProto.FLOAT16:
          weight.CopyFrom(numpy_helper.from_array(numpy_helper.to_array(weight).astype(np.float32), weight.name))
      for output in model.graph.output:
        if output.type.tensor_type.elem_type == TensorProto.FLOAT16:
          output.type.tensor_type.elem_type = TensorProto.FLOAT
      self.shapes = {x.name: tuple(d.dim_value for d in x.type.tensor_type.shape.dim) for x in model.graph.input}
      self.session = ReferenceEvaluator(model, optimized=True)
      return

    import onnxruntime as ort
    ort.disable_telemetry_events()
    options = ort.SessionOptions()
    options.intra_op_num_threads = 2
    options.log_severity_level = 3
    self.session = ort.InferenceSession(extract(path), sess_options=options, providers=['CPUExecutionProvider'])

    self.shapes = {field.name: tuple(field.shape) for field in self.session.get_inputs()}

  def run(self, tensors):
    inputs = {}
    for name, shape in self.shapes.items():
      x = np.asarray(tensors[name], np.float32)
      if x.shape != shape or not np.isfinite(x).all():
        raise ValueError('invalid N16 input')
      inputs[name] = x
    a, b = self.session.run(None, inputs)
    if a.size != 64 or b.size != 64 or not np.isfinite(a).all() or not np.isfinite(b).all():
      raise ValueError('invalid N16 navigation features')
    return a.ravel(), b.ravel()
