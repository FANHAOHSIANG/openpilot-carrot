"""Actual ORT worker integration with a tiny arithmetic graph, not a driving model."""
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest

import numpy as np

from parallax_mac_coreml import synthetic_bench


class PortableWorkerTest(unittest.TestCase):
  def test_real_ort_worker(self):
    try:
      import onnx
      import onnxruntime  # noqa: F401
    except ImportError:
      self.skipTest('Optional ONNX and ONNX Runtime not installed')
    from onnx import helper, TensorProto
    from jetlink.server.backends.ort.engine import OrtEngine
    f = TensorProto.FLOAT
    spec = SimpleNamespace(input_shapes={'new_img': (1, 2), 'state_a': (2,)},
                           output_shapes={'outputs': (1, 2), 'next_state_a': (2,)},
                           state_pairs={'state_a': 'next_state_a'})
    graph = helper.make_graph(
      [helper.make_node('Identity', ['new_img'], ['outputs']),
       helper.make_node('Add', ['state_a', 'one'], ['next_state_a'])],
      'synthetic_arithmetic',
      [helper.make_tensor_value_info(n, f, s) for n, s in spec.input_shapes.items()],
      [helper.make_tensor_value_info(n, f, s) for n, s in spec.output_shapes.items()],
      [helper.make_tensor('one', f, [2], [1., 1.])])
    model = helper.make_model(graph, opset_imports=[helper.make_opsetid('', 17)], ir_version=9)
    onnx.checker.check_model(model)
    with tempfile.TemporaryDirectory() as directory:
      file = Path(directory) / 'arithmetic.onnx'
      onnx.save(model, str(file))
      engine = OrtEngine([(str(file), ['CPUExecutionProvider'])], device='cpu')
      try:
        summary = synthetic_bench(engine, spec, 3)
        self.assertTrue(summary['all_tensors_finite'])
        np.testing.assert_array_equal(engine.host_input('state_a'), [3., 3.])
      finally:
        engine.close()


if __name__ == '__main__':
  unittest.main()
