import unittest
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import parallax_mac_coreml as bench


def fixture():
  spec = SimpleNamespace(input_shapes={'new_img': (1, 2), 'state_a': (2,)},
                         output_shapes={'outputs': (1, 3), 'next_state_a': (2,)},
                         state_pairs={'state_a': 'next_state_a'})

  class FakeEngine:
    def __init__(self):
      self.inputs = {n: SimpleNamespace(shape=s) for n, s in spec.input_shapes.items()}
      self.outputs = {n: SimpleNamespace(shape=s) for n, s in spec.output_shapes.items()}
      self.arrays = {n: np.ones(s, dtype=np.float32) for n, s in spec.input_shapes.items()}
      self.states_seen = []

    def host_input(self, name):
      return self.arrays[name]

    def run(self):
      state = self.arrays['state_a'].copy()
      self.states_seen.append(state)
      return {'outputs': np.ones((1, 3), dtype=np.float32), 'next_state_a': state + 1}

  return FakeEngine(), spec


class ResearchTest(unittest.TestCase):
  def test_recurrence_and_only_aggregate_output(self):
    engine, spec = fixture()
    summary = bench.synthetic_bench(engine, spec, 3)
    np.testing.assert_array_equal(engine.states_seen, [[0, 0], [1, 1], [2, 2]])
    self.assertEqual(summary['frames'], 3)
    self.assertTrue(summary['all_tensors_finite'])
    self.assertEqual(set(summary), {'frames', 'all_tensors_finite', 'median_ms', 'max_ms', 'synthetic_input'})

  def test_wrong_input_shape(self):
    engine, spec = fixture()
    engine.inputs['state_a'].shape = (1, 2)
    with self.assertRaisesRegex(ValueError, 'input shape mismatch'):
      bench.synthetic_bench(engine, spec, 3)

  def test_wrong_output_shape(self):
    engine, spec = fixture()
    engine.outputs['outputs'].shape = (3,)
    with self.assertRaisesRegex(ValueError, 'output shape mismatch'):
      bench.synthetic_bench(engine, spec, 3)

  def test_nonfinite_tensor(self):
    engine, spec = fixture()
    engine.run = lambda: {'outputs': np.array([[np.nan, 0, 0]]), 'next_state_a': np.zeros(2)}
    with self.assertRaisesRegex(ValueError, 'Malformed output'):
      bench.synthetic_bench(engine, spec, 3)

  def test_missing_return_tensor(self):
    engine, spec = fixture()
    engine.run = lambda: {'outputs': np.zeros((1, 3))}
    with self.assertRaisesRegex(ValueError, 'all output tensors'):
      bench.synthetic_bench(engine, spec, 3)

  def test_fractional_integer_state_is_rejected(self):
    engine, spec = fixture()
    engine.arrays['state_a'] = np.zeros(2, dtype=np.uint8)
    engine.run = lambda: {'outputs': np.zeros((1, 3)), 'next_state_a': np.array([0.5, 1.0])}
    with self.assertRaisesRegex(ValueError, 'Lossy integer'):
      bench.synthetic_bench(engine, spec, 3)

  def test_linux_cannot_claim_coreml(self):
    with patch.object(bench.platform, 'system', return_value='Linux'), patch.object(bench.platform, 'machine', return_value='x86_64'):
      with self.assertRaisesRegex(RuntimeError, 'real arm64 Mac'):
        bench.mac_coreml_bench('does-not-exist')

  def test_bound_count(self):
    engine, spec = fixture()
    with self.assertRaises(ValueError):
      bench.synthetic_bench(engine, spec, 0)


if __name__ == '__main__':
  unittest.main()
