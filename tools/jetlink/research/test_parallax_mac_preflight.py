import importlib.util
from pathlib import Path
import tempfile
import unittest
from dataclasses import replace

P = Path(__file__).with_name('parallax_mac_preflight.py')
module_spec = importlib.util.spec_from_file_location('preflight', P)
check = importlib.util.module_from_spec(module_spec)
module_spec.loader.exec_module(check)


class OfflineCompatibility(unittest.TestCase):
  def test_pinned_policy_weights(self):
    spec = check.pinned_spec()
    self.assertEqual(spec.wire_output_nelem, 2214)
    self.assertGreater(spec.wire_packed_nbytes, spec.packed_nbytes)
    check.px.HostPolicy(spec).reset()

  def test_wrong_model_identity(self):
    with self.assertRaises(ValueError):
      check.px.validate(replace(check.pinned_spec(), sha256='0'*64))

  def test_wrong_model_file(self):
    with tempfile.TemporaryDirectory() as d:
      path = Path(d) / 'incorrect.onnx'
      path.write_bytes(b'invalid')
      with self.assertRaisesRegex(ValueError, 'Graph identity'):
        check.verify_model_metadata(path, check.pinned_spec())

  def test_v2(self):
    self.assertEqual(check.negotiate_in_memory(2, {check.px.STANDARD_CAPABILITY: check.px.SPEC_SHA})[check.px.STANDARD_CAPABILITY], check.px.SPEC_SHA)

  def test_v3_never_advertises(self):
    self.assertNotIn(check.px.STANDARD_CAPABILITY,
                     check.negotiate_in_memory(3, {check.px.STANDARD_CAPABILITY: check.px.SPEC_SHA}))

  def test_missing_wrong_and_ambiguous_capability(self):
    p = check.px
    for descriptor in ({}, {p.STANDARD_CAPABILITY: 'wrong'}, {p.NOO_CAPABILITY: p.SPEC_SHA}, {p.STANDARD_CAPABILITY: p.SPEC_SHA, p.NOO_CAPABILITY: p.SPEC_SHA}):
      self.assertNotIn(p.STANDARD_CAPABILITY, check.negotiate_in_memory(2, descriptor))

  def test_unrecognized_source_contract(self):
    with tempfile.TemporaryDirectory() as d:
      p = Path(d) / 'JetlinkKit/Sources'
      (p / 'JetlinkKit').mkdir(parents=True)
      (p / 'JetlinkServer').mkdir()
      (p / 'JetlinkKit/Pinned.swift').write_text('protocolVersion: UInt16 = 3')
      (p / 'JetlinkServer/ModelSpec.swift').write_text('unrecognized ABI')
      (p / 'JetlinkServer/Session.swift').write_text('')
      with self.assertRaisesRegex(ValueError, 'Unreviewed upstream ABI'):
        check.installed_source_contract(d, check.pinned_spec())


if __name__ == '__main__':
  unittest.main()
