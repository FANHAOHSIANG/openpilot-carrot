"""File-only checks. Both target branches run against their own unmodified schemas."""
from pathlib import Path
from types import ModuleType
import importlib.util
import os
import random
import sys
import capnp

def load(root, api_path, binary):
  root = Path(root).resolve()
  cs = root / "openpilot/cereal"
  db = root / "opendbc_repo/opendbc/car"
  log = capnp.load(str(cs / "log.capnp"), imports=[str(cs), str(db)])
  return attach(log, api_path, binary)

def attach(log, api_path, binary):
  for name in ('openpilot', 'openpilot.cereal', 'openpilot.selfdrive', 'openpilot.selfdrive.pandad'):
    sys.modules[name] = ModuleType(name)
  sys.modules['openpilot.cereal'].log = log
  def module(name, path):
    spec = importlib.util.spec_from_file_location(name, str(path))
    obj = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(obj)
    return obj
  def read(enabled):
    os.environ['CARROT_RUST_CAN_RX'] = str(int(enabled))
    return module('pandad_api_impl', api_path)
  assert read(True).RX_BACKEND == 'unavailable'
  native = module('_can_rx', binary)
  sys.modules['openpilot.selfdrive.pandad']._can_rx = native
  return log, read, native

def check(log, read, native):
  api = read(True)
  ref = read(False)
  assert ref.RX_BACKEND == 'python' and api.RX_BACKEND == 'checking'
  rng = random.Random(503)
  def event(n, typ='can', valid=True):
    msg = log.Event.new_message(logMonoTime=rng.getrandbits(64), valid=valid)
    frames = msg.init(typ,n)
    for j,f in enumerate(frames):
      f.address = rng.getrandbits(29)
      f.src = rng.randrange(256)
      f.dat = rng.randbytes((0, 1, 8, 12, 16, 20, 24, 32, 48, 64)[j%10])
    return msg.to_bytes()
  def reference(x):
    return ref.can_capnp_to_list(x)
  assert api.can_capnp_to_list([]) == []
  empty = event(0)
  assert api.can_capnp_to_list([empty]) == reference([empty])
  assert api._rx_warmup == 32
  for i in range(240):
    args = [event(65 + i%60, valid=i%11 != 0), empty, event(i%3)]
    assert api.can_capnp_to_list(args) == reference(args)
    assert native.decode_can(tuple(args)) == reference(args)
  assert api.RX_BACKEND == 'rust'
  sample = [event(64)]
  assert api.can_capnp_to_list(iter(sample)) == reference(sample)
  tx = [event(3, 'sendcan')]
  assert api.can_capnp_to_list(tx,'sendcan') == ref.can_capnp_to_list(tx,'sendcan')
  assert api.RX_BACKEND == 'rust'
  for raw in (tx[0], b'', sample[0][:-8], sample[0]+b'garbage'):
    try:
      native.decode_can([raw])
    except ValueError:
      pass
    else:
      raise AssertionError('invalid event accepted')
  test = read(True)
  test._rx_decode = lambda batch: []
  assert test.can_capnp_to_list(sample) == reference(sample)
  assert test.RX_BACKEND == 'mismatch'
  def fail(batch):
    raise ValueError('simulated receive failure')
  api._rx_decode = fail
  assert api.can_capnp_to_list(sample*2) == reference(sample*2)
  assert api.RX_BACKEND == 'fallback'
  assert api.can_capnp_to_list(sample) == reference(sample)
  print('CAN receive parity, multi-event input, invalid flags, TX isolation, warm-up and fallback passed')

if __name__ == '__main__':
  check(*load(*sys.argv[1:]))
