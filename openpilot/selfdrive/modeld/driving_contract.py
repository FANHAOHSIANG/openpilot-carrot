"""Check decoded driving heads before they can change action or publication history."""
import os

import numpy as np

LEGACY_META_WIDTHS = (48, 53)
SEND_RAW_PRED = os.getenv('SEND_RAW_PRED')

# Shared by modelV2, drivingModelData, cameraOdometry and the action calculation.
_DISTRIBUTIONS = {
  'plan': (1, 33, 15), 'lane_lines': (1, 4, 33, 2), 'road_edges': (1, 2, 33, 2),
  'lead': (1, 3, 6, 4), 'pose': (1, 6), 'wide_from_device_euler': (1, 3), 'road_transform': (1, 6),
}
_PROBABILITIES = {
  'lane_lines_prob': (1, 8), 'lead_prob': (1, 3), 'desire_state': (1, 8), 'desire_pred': (1, 4, 8),
}
_META_SHAPES = tuple((1, width) for width in (*LEGACY_META_WIDTHS, 55))


def _tensor(output, name, *shapes):
  value = output.get(name)
  if not isinstance(value, np.ndarray) or value.dtype.kind != 'f' or not value.size or (shapes and value.shape not in shapes):
    raise ValueError(f'Missing or incompatible driving output: {name}')
  if not np.isfinite(value).all() or (value.itemsize > 4 and np.abs(value).max() > np.finfo(np.float32).max):
    raise ValueError(f'Invalid driving output: {name}')
  return value


def validate_output(output: dict) -> None:
  if not isinstance(output, dict):
    raise ValueError('Expected decoded driving outputs')
  for name, shape in _DISTRIBUTIONS.items():
    _tensor(output, name, shape)
    if _tensor(output, name + '_stds', shape).min() < 0:
      raise ValueError(f'Negative standard deviation: {name}_stds')
  for name, shape in _PROBABILITIES.items():
    value = _tensor(output, name, shape)
    if value.min() < 0 or value.max() > 1:
      raise ValueError(f'Invalid probability: {name}')

  meta = _tensor(output, 'meta', *_META_SHAPES)
  legacy = meta.shape[1] in LEGACY_META_WIDTHS
  if output.get('_sunny_legacy_meta', legacy) is not legacy or meta.min() < 0 or meta.max() > 1:
    raise ValueError('Invalid meta layout or probability')

  # Carrot's parser returns the four raw action values for 1.0. Sunny's
  # parser decodes the two means. Plan-only models have neither head.
  if 'action' in output:
    _tensor(output, 'action', (1, 2), (1, 4))
  if 'desired_curvature' in output:
    _tensor(output, 'desired_curvature', (1, 1))
  if '_sunny_curvature' in output:
    curvature = output['_sunny_curvature']
    if not isinstance(curvature, (float, np.floating)) or not np.isfinite(curvature) or abs(float(curvature)) > float(np.finfo(np.float32).max):
      raise ValueError('Invalid _sunny_curvature')
  if SEND_RAW_PRED or 'raw_pred' in output:
    raw = _tensor(output, 'raw_pred')
    if raw.ndim != 1:
      raise ValueError('Invalid raw_pred layout')
