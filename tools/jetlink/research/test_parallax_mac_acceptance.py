import unittest
from unittest.mock import patch
import numpy as np
from test_parallax_mac_coreml import fixture
import parallax_mac_acceptance as bench


class AcceptanceTest(unittest.TestCase):
  def test_measured_after_warmup(self):
    engine, spec = fixture()
    # Real spec contains 4-D image; fixture is 2-D and pattern works on both.
    metrics, samples = bench.measure(engine, spec, 4, 2, 2)
    self.assertEqual(metrics['frames'], 4)
    self.assertEqual(metrics['warmup_frames'], 2)
    self.assertEqual(len(samples), 2)
    np.testing.assert_array_equal(samples[0]['next_state_a'], [3,3])
    np.testing.assert_array_equal(samples[1]['next_state_a'], [4,4])
    self.assertEqual(len(engine.states_seen), 6)
    self.assertNotIn('outputs', metrics)
    self.assertGreaterEqual(metrics['max_ms'], metrics['p95_ms'])

  def test_compare_exact_and_changed(self):
    a = [{'x': np.array([1., 2.])}]
    self.assertEqual(bench.compare(a, a)['x']['max_abs'], 0)
    b = [{'x': np.array([2., 2.])}]
    x = bench.compare(a,b)['x']
    self.assertEqual(x['max_abs'], 1)
    self.assertAlmostEqual(x['max_rmse'], 2 ** -.5)
    self.assertAlmostEqual(x['max_relative_l2'], 5 ** -.5)

  def test_compare_refuses_nonfinite(self):
    with self.assertRaises(ValueError):
      bench.compare([{'x':np.array([1.])}],[{'x':np.array([np.nan])}])

  def test_compare_refuses_shape_or_missing_frames(self):
    with self.assertRaises(ValueError):
      bench.compare([{'x':np.array([1.])}],[])
    with self.assertRaises(ValueError):
      bench.compare([{'x':np.array([1.])}],[{'x':np.ones((1,1))}])

  def test_invalid_frame_counts(self):
    engine, spec = fixture()
    for frames, warmup, samples in ((0,0,1),(2,11,1),(2,1,3),(51,1,1)):
      with self.assertRaises(ValueError):
        bench.measure(engine,spec,frames,warmup,samples)

  def test_missing_platform_fails_before_model(self):
    with patch.object(bench,'machine_report',return_value={'os':'Linux','architecture':'x86_64'}):
      with self.assertRaisesRegex(RuntimeError,'macOS arm64'):
        bench.acceptance('nonexistent')

  def test_bad_recurrence_is_refused(self):
    engine,spec=fixture()
    engine.arrays['state_a']=np.zeros(2,dtype=np.uint8)
    engine.run=lambda:{'outputs':np.zeros((1,3)), 'next_state_a':np.array([.25,1.])}
    with self.assertRaisesRegex(ValueError,'Lossy integer'):
      bench.step(engine,spec)

  def test_virtualized_mac_never_reports_physical(self):
    def sysctl(args,**kwargs):
      return {'hw.model':'VirtualMac2,1','kern.hv_vmm_present':'1'}[args[-1]]
    with patch.object(bench.platform,'system',return_value='Darwin'), patch.object(bench.subprocess,'check_output',side_effect=sysctl):
      x=bench.machine_report()
      self.assertTrue(x['virtualized'])
      self.assertFalse(x['physical_mac_confirmed'])


if __name__ == '__main__':
  unittest.main()
