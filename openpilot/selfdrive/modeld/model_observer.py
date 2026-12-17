"""Run the selected graph on synthetic NV12 pairs only. No camera sockets, publishers or actuator interface."""
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

import numpy as np

from openpilot.common import internal_models, sunny_models as choices
from openpilot.system.camerad.cameras.nv12_info import get_nv12_info


def create(key, width, height):
  if key in choices.catalog():
    from openpilot.selfdrive.modeld.sunny_runner import SunnyModelState
    return SunnyModelState(width, height, key)
  if key in internal_models.MODELS:
    from openpilot.selfdrive.modeld.modeld import ModelState
    path = None if key == 'cd210' else internal_models.compile_verified(key)
    return ModelState(width, height, False, path, enable_shadow=False)
  from openpilot.selfdrive.modeld.precompiled_runner import PrecompiledModelState
  path = choices.legacy_path(key)
  if path is None:
    raise ValueError('Select and download this external model first')
  return PrecompiledModelState(width, height, path)


def exercise(key, width, height, parked, runs=3):
  from openpilot.sunnypilot.modeld_v2.tw_runtime import startup_transforms

  def check():
    if not parked():
      raise RuntimeError('Parking state changed')

  check()
  stride, y_height, _, size = get_nv12_info(width, height)
  frames = {k: SimpleNamespace(data=np.full(size, 128, dtype=np.uint8), width=width, height=height,
                               stride=stride, uv_offset=stride * y_height) for k in ('img', 'big_img')}
  transforms = startup_transforms((width, height))
  inputs = {'desire_pulse': np.zeros(8, np.float32), 'action_t': np.array([.3, .875], np.float32),
            'lateral_control_params': np.zeros(2, np.float32), 'traffic_convention': np.array([1., 0.], np.float32)}
  runner = create(key, width, height)
  timings = []
  try:
    for _ in range(runs):
      check()
      start = time.monotonic()
      result = runner.run(frames, transforms, inputs, False)
      check()
      if not isinstance(result, dict) or getattr(runner, 'held_output', False) is True:
        raise ValueError('Missing or held model output')
      plan = np.asarray(result.get('plan'))
      if plan.shape != (1, 33, 15) or not np.isfinite(plan).all():
        raise ValueError('Invalid observation plan')
      if 'action' in result and not np.isfinite(result['action']).all():
        raise ValueError('Invalid observation action')
      timings.append(round((time.monotonic() - start) * 1000, 2))
    return {'id': key, 'ms': timings, 'camera': [width, height]}
  finally:
    if hasattr(runner, 'close'):
      runner.close()


def observe(profile, parked, present, size, progress=None):
  attempted = []
  candidates = []
  if profile['primary'] == 'auto' and present:
    candidates.append(profile['large'])
  candidates.extend((profile['small'], 'cd210'))
  for key in dict.fromkeys(candidates):
    if not parked():
      raise RuntimeError('Parking state changed')
    if progress:
      progress('probing', key, 0, None)
    try:
      result = exercise(key, *size, parked)
    except Exception as exc:
      if not parked():
        raise RuntimeError('Parking state changed') from exc
      attempted.append({'id': key, 'error': type(exc).__name__})
      continue
    return {'passed': True, 'failures': attempted, 'usb': present, **result}
  return {'passed': False, 'failures': attempted, 'usb': present}


class IgnitionUnavailable(RuntimeError):
  pass


def ignition_off(states, unknown, now):
  # pandaStates is published at 10 Hz. Software offroad by itself can also mean
  # startup is inhibited while the ignition is on.
  rows = states['pandaStates']
  return (states.valid['pandaStates'] and 0 <= now - states.logMonoTime['pandaStates'] <= 500_000_000
          and len(rows) > 0 and all(row.pandaType != unknown and not (row.ignitionLine or row.ignitionCan) for row in rows))


def ignition_monitor():
  from openpilot.cereal import log, messaging
  states = messaging.SubMaster(['pandaStates'])

  def check(timeout=0):
    states.update(timeout)
    if not ignition_off(states, log.PandaState.PandaType.unknown, time.monotonic_ns()):
      raise IgnitionUnavailable('Missing fresh ignition-off confirmation')

  check(1000)
  return check


def probe(which, parked, progress=None):
  """One process group per explicit test. Loss of parked state also stops a blocked compiler or GPU load."""
  if which not in ('boot', 'next') or not parked():
    raise ValueError('Park before testing')
  with choices.choice_lock(), tempfile.TemporaryDirectory() as tmp:
    if which == 'boot' and not choices.prefs(True):
      raise ValueError('Missing startup snapshot')
    # Monitor from the parent, even when the compiler or a GPU call blocks.
    check_ignition = ignition_monitor()
    if not parked():
      raise RuntimeError('Parking state changed')
    path = Path(tmp) / 'result.json'
    cmd = [sys.executable, '-m', 'openpilot.selfdrive.modeld.model_observer', which, str(path)]
    deadline = time.monotonic() + 240
    child = subprocess.Popen(cmd, start_new_session=True, cwd=choices.library.ROOT)
    try:
      last = None
      while child.poll() is None:
        check_ignition()
        if not parked() or time.monotonic() > deadline:
          raise RuntimeError('Parked observation interrupted')
        stage = choices.library.read_json(path).get('testing')
        if progress and stage and stage != last:
          progress('probing', stage, 0, None)
          last = stage
        time.sleep(.05)
      check_ignition()
      result = choices.library.read_json(path)
      if child.returncode or 'passed' not in result or not parked():
        raise RuntimeError('Observation unavailable')
      return result
    finally:
      if child.poll() is None:
        try:
          os.killpg(child.pid, signal.SIGKILL)
        except ProcessLookupError:
          pass
        child.wait(timeout=3)


def main():
  from openpilot.common.device_inference import C4
  from openpilot.common.params import Params
  from openpilot.selfdrive.modeld.helpers import usbgpu_present
  which, path = sys.argv[1:]
  params = Params()

  def parked():
    return (choices.parked(params) and not params.get_bool('UsbGpuActive') and not params.get_bool('UsbGpuLoading')
            and os.getppid() == parent and parent > 1)

  parent = os.getppid()
  if which not in ('boot', 'next') or not parked():
    raise RuntimeError('Observer unavailable')
  profile = choices.selection(which == 'boot')
  result = observe(profile, parked, usbgpu_present(), (1344, 760) if C4 else (1928, 1208),
                   lambda _, key, *_rest: choices.library.atomic_json(Path(path), {'testing': key}))
  if parked():
    choices.library.atomic_json(Path(path), result)


if __name__ == '__main__':
  main()
