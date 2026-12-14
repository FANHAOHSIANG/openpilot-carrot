"""Per-result model provenance, adapted from TonyBinheWu/sunnypilot 5d4fb5f9 (MIT).
This never selects or reruns a model. Do not use desired model or device preferences.
"""
from pathlib import Path
import re


def artifact_key(path, usb):
  try:
    p = Path(path)
  except (TypeError, ValueError):
    return ''
  if not usb:
    return 'driving_tinygrad' if p.name == 'driving_tinygrad.pkl' else ''
  if p.name == 'model.pkl' and re.fullmatch('[a-f0-9]{64}', p.parent.name):
    return p.parent.name
  match = re.fullmatch(r'big_driving_([a-f0-9]{16})_tinygrad\.pkl', p.name)
  return match[1] if match else ''


def identity(runner):
  if hasattr(runner, 'small'):
    active = getattr(runner, 'active', None)
    if active is True:
      return 'jetlink', getattr(getattr(runner, 'spec', None), 'sha256', '')
    if active is not False:
      return 'unknown', ''
    runner = runner.small
  if getattr(runner, 'held_output', False) or type(getattr(runner, 'usbgpu', None)) is not bool:
    return 'unknown', ''
  key = getattr(runner, 'observer_key', '')
  if not key and runner.usbgpu and getattr(runner, 'pkl_path', None):
    key = artifact_key(runner.pkl_path, True)
  if not isinstance(key, str) or not key or key.lower() == 'lat2v':
    return 'unknown', ''
  return ('usbGpu' if runner.usbgpu else 'internal'), key


def stamp_identity(message, runner):
  try:
    source, key = identity(runner)
    if source == 'unknown' or not isinstance(key, str) or not re.fullmatch(r'[a-zA-Z0-9_-]{1,64}', key):
      return
    message.actionModelId = key
    message.actionModelSource = source
  except Exception:
    # Optional diagnostics may be absent on a mixed-schema desktop replay.
    return
