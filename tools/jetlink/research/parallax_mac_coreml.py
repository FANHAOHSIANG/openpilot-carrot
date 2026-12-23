#!/usr/bin/env python3
"""Isolated Apple Silicon Parallax graph port/bench. No vehicle link or control."""
from __future__ import annotations

import argparse
import json
import platform
import sys
import tempfile
import time
from pathlib import Path

import numpy as np

from parallax_mac_preflight import pinned_spec, verify_model_metadata


def check_engine(engine, spec):
  """Validate every named tensor; no tolerated reshape for recurrent state."""
  for real, expected, label in ((engine.inputs, spec.input_shapes, 'input'),
                                (engine.outputs, spec.output_shapes, 'output')):
    if set(real) != set(expected):
      raise ValueError(f'{label} tensor names do not match pinned graph')
    for name, shape in expected.items():
      if tuple(real[name].shape) != tuple(shape):
        raise ValueError(f'{label} shape mismatch: {name}')
  if not spec.state_pairs:
    raise ValueError('Expected a stateful graph')
  for state, output in spec.state_pairs.items():
    if spec.input_shapes[state] != spec.output_shapes[output]:
      raise ValueError(f'State feedback shape mismatch: {state}')


def synthetic_bench(engine, spec, frames):
  """Run a synthetic sequence; only aggregate metadata is returned."""
  if not 2 <= frames <= 50:
    raise ValueError('Frame count must be 2–50')
  check_engine(engine, spec)
  for name in spec.input_shapes:
    engine.host_input(name).fill(0)
  durations = []
  for _ in range(frames):
    started = time.monotonic_ns()
    outputs = engine.run()
    if set(outputs) != set(spec.output_shapes):
      raise ValueError('Engine did not return all output tensors')
    for name, shape in spec.output_shapes.items():
      values = outputs[name]
      if tuple(values.shape) != tuple(shape) or not np.isfinite(values).all():
        raise ValueError(f'Malformed output tensor: {name}')
    for state, output in spec.state_pairs.items():
      target = engine.host_input(state)
      values = outputs[output]
      if np.issubdtype(target.dtype, np.integer):
        limits = np.iinfo(target.dtype)
        if (np.any(values < limits.min) or np.any(values > limits.max)
            or np.any(values != np.trunc(values))):
          raise ValueError(f'Lossy integer recurrent state: {state}')
      with np.errstate(over='raise', invalid='raise'):
        np.copyto(target, values, casting='unsafe' if np.issubdtype(target.dtype, np.integer) else 'same_kind')
      if not np.isfinite(target).all():
        raise ValueError(f'Non-finite converted recurrent state: {state}')
    durations.append((time.monotonic_ns() - started) / 1e6)
  # No raw action, array, scene or driving command is exposed or persisted.
  return {'frames': frames, 'all_tensors_finite': True,
          'median_ms': round(float(np.median(durations)), 3),
          'max_ms': round(max(durations), 3), 'synthetic_input': True}


def report_progress(stage, fraction, detail):
  print(f'{stage} {fraction:.0%}: {detail}', file=sys.stderr)


def check_coreml_preparation(model):
  """Run the exact CoreML ONNX graph rewrite, without loading an engine."""
  import onnx
  from jetlink.server.backends.ort import _prepared_model
  spec = pinned_spec()
  verify_model_metadata(model, spec)
  graph = _prepared_model(Path(model), for_ane=False, for_coreml=True)
  def shapes(tensors):
    return {v.name: tuple(d.dim_value for d in v.type.tensor_type.shape.dim) for v in tensors}
  if shapes(graph.graph.input) != spec.input_shapes or shapes(graph.graph.output) != spec.output_shapes:
    raise ValueError('CoreML rewriting changed the pinned tensor contract')
  onnx.checker.check_model(graph)
  return {'graph_metadata_verified': True, 'coreml_onnx_rewrite_verified': True,
          'onnx_checker_passed': True, 'coreml_engine_compiled': False,
          'model_inference_tested': False, 'ready_for_driving': False}


def mac_coreml_bench(model, frames=3):
  if (platform.system(), platform.machine()) != ('Darwin', 'arm64'):
    raise RuntimeError('The Apple Silicon CoreML check requires a real arm64 Mac, not an emulator or Linux.')
  spec = pinned_spec()
  verify_model_metadata(model, spec)
  from jetlink.server.backends.ort import OrtBackend
  backend = OrtBackend(device='coreml')
  # Never reuse or overwrite the user's regular JetLink cache.
  with tempfile.TemporaryDirectory(prefix='parallax-coreml-offline-') as directory:
    artifact = Path(directory) / 'graph.ortcache'
    backend.build(Path(model), artifact, report=report_progress)
    engine = backend.load(artifact, report=report_progress)
    try:
      providers = engine.providers
      if not providers or any('CoreMLExecutionProvider' not in session for session in providers):
        raise RuntimeError('CoreML provider not present in every model session')
      metrics = synthetic_bench(engine, spec, frames)
    finally:
      engine.close()
  return {'platform': 'macOS arm64', 'providers': providers, 'graph': spec.sha256,
          'graph_metadata_verified': True, 'synthetic_graph_test': metrics,
          'coreml_full_graph_placement_verified': False,
          'native_jetlink_app_ported': False, 'vehicle_control_tested': False,
          'ready_for_driving': False}


if __name__ == '__main__':
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument('--model', required=True, type=Path, help='Verified, pinned Parallax ONNX')
  parser.add_argument('--frames', type=int, default=3, choices=range(2, 51), metavar='2–50')
  parser.add_argument('--prepare-check', action='store_true', help='Graph rewrite and ONNX validation only, even on Linux')
  args = parser.parse_args()
  report = check_coreml_preparation(args.model) if args.prepare_check else mac_coreml_bench(args.model, args.frames)
  print(json.dumps(report, indent=2))
