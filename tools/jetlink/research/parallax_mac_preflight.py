#!/usr/bin/env python3
"""Offline Parallax/Mac feasibility check. Never connects to a vehicle or starts a server."""
from __future__ import annotations

import argparse
import json
import platform
import re
import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT / 'third_party/jetlink'), str(ROOT)]

from jetlink import parallax_wire as px
from jetlink import protocol as P
from jetlink.spec import ModelSpec, sha256_file, spec_from_onnx
from jetlink.server.session import Session
from jetlink.transport.base import Message


def pinned_spec():
  path = ROOT / 'openpilot/selfdrive/modeld/model_catalog/parallax.json'
  spec = ModelSpec.from_dict(json.loads(path.read_text()))
  px.validate(spec)
  return spec


def installed_source_contract(source, spec):
  """Calculate the unmodified Swift model ABI; no handshake is spoofed."""
  sources = Path(source) / 'JetlinkKit/Sources'
  pinned = (sources / 'JetlinkKit/Pinned.swift').read_text()
  model = (sources / 'JetlinkServer/ModelSpec.swift').read_text()
  session = (sources / 'JetlinkServer/Session.swift').read_text()
  version = int(re.search(r'protocolVersion:\s*UInt16\s*=\s*(\d+)', pinned).group(1))
  if 'outputCount - (hiddenRange?.count ?? 0)' not in model or 'warpedBytes + packedBytes' not in model:
    raise ValueError('Unreviewed upstream ABI; do not infer compatibility')
  hidden = spec.output_slices['hidden_state']
  supported = px.STANDARD_CAPABILITY in session
  return {'protocol': version, 'parallax_capability_in_session': supported,
          'base_scalar_bytes': spec.packed_nbytes,
          'generic_reply_floats': spec.output_nelem - (hidden.stop - hidden.start),
          'parallax_protocol': 2, 'parallax_scalar_bytes': spec.wire_packed_nbytes,
          'parallax_reply_floats': spec.wire_output_nelem,
          'handshake_prerequisites_visible': version == 2 and supported,
          'native_app_support_verified': False}


def negotiate_in_memory(protocol, descriptor):
  """Exercise actual vendored session greeting against a memory-only transport."""
  telemetry = SimpleNamespace(read=lambda: {})
  host = SimpleNamespace(telemetry=telemetry,
                         backend=SimpleNamespace(describe=lambda: {'backend': 'ort', 'device': 'offline-mock', 'runtime_version': 'mock'}),
                         status=lambda *_: {'state': 'not_ready'},
                         loaded_sha=lambda: None,
                         cache=SimpleNamespace(inventory=lambda: []), sleep_after=0)
  sent = []

  def capture(msg_type, seq, parts, flags):
    sent.append((msg_type, seq, json.loads(b''.join(parts))))

  transport = SimpleNamespace(protocol_version=protocol, send=capture)
  session = Session(transport, host)
  # Block-codec compilation is unrelated to this check; no sockets or USB.
  session._block_codec_available = lambda: False
  msg = Message(P.Msg.HELLO_REQ, 1, 0, memoryview(json.dumps({'client': descriptor}).encode()))
  session.handle(msg)
  assert len(sent) == 1 and sent[0][:2] == (P.Msg.HELLO_RESP, 1)
  return sent[0][2]


def verify_model_metadata(path, spec):
  digest, size = sha256_file(str(path))
  if (digest, size) != (spec.sha256, spec.nbytes):
    raise ValueError('Graph identity does not match the pinned Parallax artifact')
  actual = spec_from_onnx(str(path), spec.frame_skip, digest, size)
  px.validate(actual)
  if actual.to_dict() != spec.to_dict():
    raise ValueError('Graph tensor metadata differs from pinned contract')
  return True


def preflight(source, probe_coreml=False, model=None):
  if px.V8:
    raise RuntimeError('This preflight is only for standard Parallax, not NOO v8')
  spec = pinned_spec()
  policy = px.HostPolicy(spec)  # verifies pinned policy weights; no predictions are run
  policy.reset()
  tests = {}
  offers = {'matching_v2': (2, {px.STANDARD_CAPABILITY: px.SPEC_SHA}),
            'matching_v3': (3, {px.STANDARD_CAPABILITY: px.SPEC_SHA}),
            'missing_capability': (2, {}),
            'wrong_contract': (2, {px.STANDARD_CAPABILITY: 'wrong'}),
            'noo_only': (2, {px.NOO_CAPABILITY: px.SPEC_SHA}),
            'ambiguous': (2, {px.STANDARD_CAPABILITY: px.SPEC_SHA, px.NOO_CAPABILITY: px.SPEC_SHA})}
  for name, (version, descriptor) in offers.items():
    report = negotiate_in_memory(version, descriptor)
    matched = report.get(px.STANDARD_CAPABILITY) == px.SPEC_SHA
    expected = name == 'matching_v2'
    tests[name] = matched == expected
  if not all(tests.values()):
    raise RuntimeError('Unexpected handshake compatibility')
  apple = platform.system() == 'Darwin' and platform.machine() == 'arm64'
  providers = None
  if probe_coreml and apple:
    from jetlink.server.backends.ort import available_providers
    providers = available_providers()
  return {'native_app': installed_source_contract(source, spec),
          'host_policy_init': True, 'memory_handshakes': tests,
          'graph_metadata_verified': verify_model_metadata(model, spec) if model else False,
          'apple_silicon': apple, 'ort_providers': providers,
          'coreml_graph_tested': False, 'vehicle_control_tested': False,
          'ready_for_driving': False}


if __name__ == '__main__':
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument('--jetlink-source', required=True, type=Path)
  parser.add_argument('--model', type=Path, help='Optional pinned ONNX; verify hash and metadata only')
  parser.add_argument('--probe-coreml', action='store_true', help='Check provider availability on Apple Silicon only; no inference')
  args = parser.parse_args()
  print(json.dumps(preflight(args.jetlink_source, args.probe_coreml, args.model), indent=2))
