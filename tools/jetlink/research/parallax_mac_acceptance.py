#!/usr/bin/env python3
"""Mac Parallax research-only CPU/CoreML comparison. No sockets or vehicle input."""
from __future__ import annotations

import argparse
import json
import platform
import subprocess
import tempfile
import time
from pathlib import Path

import numpy as np

from parallax_mac_coreml import check_engine, report_progress
from parallax_mac_preflight import pinned_spec, verify_model_metadata

BUDGET_MS = 50.0


def machine_report():
  def sysctl(key):
    try:
      return subprocess.check_output(['sysctl', '-n', key], text=True, timeout=3,
                                     stderr=subprocess.DEVNULL).strip()
    except (OSError, subprocess.SubprocessError):
      return None
  mac = platform.system() == 'Darwin'
  model = sysctl('hw.model') if mac else None
  vmm = sysctl('kern.hv_vmm_present') if mac else None
  virtual = (vmm == '1' or bool(model and model.startswith('VirtualMac'))
             or (mac and 'VMAPPLE' in platform.version().upper()))
  # Missing values are not proof of physical hardware.
  physical = bool(mac and model and model.startswith('Mac') and vmm == '0' and not virtual)
  return {'os': platform.system(), 'version': platform.mac_ver()[0] if mac else platform.release(),
          'architecture': platform.machine(), 'hardware_model': model,
          'virtualized': virtual, 'physical_mac_confirmed': physical}


def step(engine, spec):
  out = engine.run()
  if set(out) != set(spec.output_shapes):
    raise ValueError('Missing or extra output tensor')
  for name, shape in spec.output_shapes.items():
    if tuple(out[name].shape) != tuple(shape) or not np.isfinite(out[name]).all():
      raise ValueError(f'Invalid output tensor: {name}')
  for name, output in spec.state_pairs.items():
    dest, src = engine.host_input(name), out[output]
    if np.issubdtype(dest.dtype, np.integer):
      limits = np.iinfo(dest.dtype)
      if (np.any(src < limits.min) or np.any(src > limits.max)
          or np.any(src != np.trunc(src))):
        raise ValueError(f'Lossy integer state: {name}')
    with np.errstate(over='raise', invalid='raise'):
      np.copyto(dest, src, casting='unsafe' if np.issubdtype(dest.dtype, np.integer) else 'same_kind')
    if not np.isfinite(dest).all():
      raise ValueError(f'Invalid state: {name}')
  return out


def init(engine, spec):
  check_engine(engine, spec)
  for name in spec.input_shapes:
    engine.host_input(name).fill(0)


def image_pattern(engine, index):
  # Deterministic synthetic image pattern; no camera access or actual scene.
  img = engine.host_input('new_img')
  img.fill(index % 3)
  img[..., ::2, ::2] = (index + 1) % 3


def measure(engine, spec, frames, warmup, sample_count):
  if not (2 <= frames <= 50 and 0 <= warmup <= 10 and 1 <= sample_count <= frames):
    raise ValueError('Invalid bounded measurement sizes')
  init(engine, spec)
  times, samples = [], []
  for index in range(warmup + frames):
    image_pattern(engine, index)
    start = time.monotonic_ns()
    outputs = step(engine, spec)
    elapsed = (time.monotonic_ns() - start) / 1e6
    if index >= warmup:
      times.append(elapsed)
      if len(samples) < sample_count:
        samples.append({k: v.copy() for k, v in outputs.items()})
  stats = {'frames': frames, 'warmup_frames': warmup,
           'median_ms': round(float(np.median(times)), 3),
           'p95_ms': round(float(np.percentile(times, 95)), 3),
           'max_ms': round(max(times), 3),
           'over_50ms': sum(t > BUDGET_MS for t in times),
           'all_tensors_finite': True}
  return stats, samples


def compare(cpu, candidate):
  if len(cpu) != len(candidate) or not cpu:
    raise ValueError('Reference sample count mismatch')
  result = {}
  for ref, got in zip(cpu, candidate, strict=True):
    if set(ref) != set(got):
      raise ValueError('Reference output names mismatch')
    for name in ref:
      a, b = ref[name].astype(np.float64), got[name].astype(np.float64)
      if a.shape != b.shape or not np.isfinite(a).all() or not np.isfinite(b).all():
        raise ValueError('Invalid comparison input')
      diff = a - b
      entry = result.setdefault(name, {'max_abs': 0.0, 'max_rmse': 0.0, 'max_relative_l2': 0.0})
      entry['max_abs'] = max(entry['max_abs'], float(np.max(np.abs(diff))))
      entry['max_rmse'] = max(entry['max_rmse'], float(np.sqrt(np.mean(diff * diff))))
      entry['max_relative_l2'] = max(entry['max_relative_l2'], float(np.linalg.norm(diff.ravel()) /
                                                                     max(np.linalg.norm(a.ravel()), 1e-12)))
  return result


def run_engine(model, spec, device, frames, warmup, sample_count):
  from jetlink.server.backends.ort import OrtBackend
  backend = OrtBackend(device=device)
  with tempfile.TemporaryDirectory(prefix=f'parallax-{device}-research-') as temp:
    artifact = Path(temp) / 'model.ortcache'
    start = time.monotonic()
    backend.build(model, artifact, report=report_progress)
    build_s = time.monotonic() - start
    engine = backend.load(artifact, report=report_progress)
    try:
      providers = engine.providers
      required = 'CoreMLExecutionProvider' if device == 'coreml' else 'CPUExecutionProvider'
      if not providers or any(required not in session for session in providers):
        raise RuntimeError(f'{required} not available in every session')
      stats, samples = measure(engine, spec, frames, warmup, sample_count)
      stats.update({'providers': providers, 'build_seconds': round(build_s, 3)})
      return stats, samples
    finally:
      engine.close()


def acceptance(model, frames=20, warmup=3, reference_frames=3, cpu_only=False):
  machine = machine_report()
  if not cpu_only and (machine['os'], machine['architecture']) != ('Darwin', 'arm64'):
    raise RuntimeError('CoreML acceptance requires macOS arm64')
  if not 2 <= reference_frames <= frames <= 50 or not 0 <= warmup <= 10:
    raise ValueError('Invalid measurement bounds')
  spec = pinned_spec()
  verify_model_metadata(model, spec)
  cpu_stats, cpu_samples = run_engine(model, spec, 'cpu', reference_frames, warmup, reference_frames)
  result = {'machine': machine, 'model_sha256': spec.sha256, 'model_verified': True,
            'cpu_reference': cpu_stats, 'synthetic_only': True, 'native_app_ported': False,
            'vehicle_control_tested': False, 'ready_for_driving': False}
  if not cpu_only:
    gpu_stats, gpu_samples = run_engine(model, spec, 'coreml', frames, warmup, reference_frames)
    result.update({'coreml': gpu_stats, 'comparison': compare(cpu_samples, gpu_samples),
                   'graph_within_50ms_every_sample': gpu_stats['over_50ms'] == 0,
                   'full_gpu_placement_verified': False,
                   'numerical_equivalence_certified': False,
                   'end_to_end_latency_verified': False})
  return result


if __name__ == '__main__':
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument('--model', type=Path, required=True)
  parser.add_argument('--frames', type=int, default=20)
  parser.add_argument('--warmup', type=int, default=3)
  parser.add_argument('--reference-frames', type=int, default=3)
  parser.add_argument('--cpu-only', action='store_true')
  args = parser.parse_args()
  print(json.dumps(acceptance(args.model, args.frames, args.warmup, args.reference_frames, args.cpu_only),
                   indent=2, allow_nan=False))
