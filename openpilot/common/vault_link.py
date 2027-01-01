"""Vault USB transport policy. A choice cannot change the current kernel boot."""
import os
import time
from pathlib import Path

from openpilot.common import big_model_catalog as library

HEART = Path('/dev/shm/carrot-vault-ncm.json')
LOCAL = Path('/dev/shm/carrot-vault-local.json')
MODES = ('normal', 'transfer')


def policy():
  return library.storage() / 'vault-transport.json'


def selection():
  data = library.read_json(policy())
  boot = library.boot_id()
  if boot in ('', 'desktop') or data.get('next') not in MODES or data.get('current') not in MODES or not data.get('boot'):
    return 'normal', 'normal'
  return (data['current'] if data['boot'] == boot else data['next']), data['next']


def active():
  return selection()[0] == 'transfer'


def stage(mode):
  boot = library.boot_id()
  if mode not in MODES or boot in ('', 'desktop'):
    raise ValueError('invalid mode or boot')
  with library.library_lock():
    library.atomic_json(policy(), {'boot': boot, 'current': selection()[0], 'next': mode}, durable=True)


def local_started():
  # One startup signal only. No file access or monitoring in the inference loop.
  try:
    library.atomic_json(LOCAL, {'pid': os.getpid(), 'boot': library.boot_id()})
  except OSError:
    pass


def local_process():
  m = library.read_json(LOCAL)
  pid = m.get('pid')
  return (type(pid) is int and pid > 1 and m.get('boot') == library.boot_id()
          and Path(f'/proc/{pid}').exists())


def fresh(sm, names, age):
  now = time.monotonic_ns()
  return all(sm.valid[k] and 0 <= now - sm.logMonoTime[k] <= age * 1e9 for k in names)


def parked(sm):
  car, ctrl = sm['carState'], sm['carControl']
  return (fresh(sm, ('carState', 'carControl', 'selfdriveState'), .35)
          and car.canValid and car.standstill and str(car.gearShifter) == 'park' and abs(car.vEgo) < .01
          and abs(car.vEgoRaw) < .01 and not sm['selfdriveState'].enabled
          and not (ctrl.enabled or ctrl.latActive or ctrl.longActive or sm['selfdriveState'].active))


def can_stage():
  from openpilot.cereal import messaging
  from openpilot.common.params import Params
  sm = messaging.SubMaster(['carState', 'carControl', 'selfdriveState'])
  end = time.monotonic() + .8
  good = 0
  while time.monotonic() < end:
    sm.update(80)
    if sm.updated['carState']:
      good = good + 1 if parked(sm) else 0
      if good >= 5:
        return not Params().get_bool('IsEngaged')
  return False


def eligible(sm, params):
  ds = sm['deviceState']
  return bool(fresh(sm, ('modelV2', 'cameraOdometry', 'drivingModelData'), .25) and fresh(sm, ('deviceState',), 2.5)
              and local_process() and not params.get_bool('UsbGpuActive') and not params.get_bool('UsbGpuLoading')
              and str(ds.thermalStatus) in ('green', 'yellow') and 0 < ds.memoryUsagePercent < 90
              and 0 < sm['modelV2'].modelExecutionTime < .05)


def network_session(cable, attached, power):
  from openpilot.cereal import messaging
  from openpilot.common.params import Params
  sm = messaging.SubMaster(['modelV2', 'deviceState', 'cameraOdometry', 'drivingModelData'])
  params = Params()
  cable.start()
  # Retain the helper-owned DHCP interface without an inference listener.
  cable.listener.close()
  cable.listener = None
  streak = 0
  while attached():
    cable._check_interface()
    power.step()
    sm.update(0)
    streak = min(3, streak + 1) if eligible(sm, params) and sm.updated['modelV2'] else 0
    library.atomic_json(HEART, {'at': time.monotonic(), 'ready': streak >= 3})
    time.sleep(.25)


def status():
  current, pending = selection()
  data = library.read_json(HEART)
  at = data.get('at')
  live = current == 'transfer' and type(at) in (int, float) and 0 <= time.monotonic() - at < .9
  return {'ok': True, 'current': current, 'pending': pending, 'network': bool(live),
          'ready': bool(live and data.get('ready') is True and local_process())}
