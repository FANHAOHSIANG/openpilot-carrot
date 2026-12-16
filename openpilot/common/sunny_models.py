"""Immutable sunnypilot selector snapshot and offroad installation for both accelerators."""
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile
import threading
import urllib.request
import zipfile
from functools import lru_cache

from openpilot.common import big_model_catalog as library, openpilot10_models as op10
from openpilot.common.model_download import copy_download, notify, reserve_space

# Plain kernels retain their build metadata. The loader uses the tinygrad submodule
# paired with sunnypilot modeld_v2 at abada631, which reads both catalog generations.
ETCW = 'sunny-28-24-b42fec8f40'
ETCW_TW = f'{ETCW}-tw-sides-v1'
ETCW_DUAL = f'{ETCW}-tw-dual-v2'
ETCW_FOVEATED = f'{ETCW}-pr2144-tw-v1'
ETCW_REVISION = 2
ETCW_CHOICE = f'{ETCW}-r{ETCW_REVISION}'
LAT2V_NAME = 'lat2v (Nvidia)'
RUNTIME_REF = '92b742f711c7d216fd3ed7a46a30a959e3c43bd4'
RUNTIME_SHA = 'b51c8befd2a9ee06e9e500531ef99da379c7f4b368f406d7d44e2e05e6efd7e6'
WARPS = {
  'driving_warp_1344x760_tinygrad.pkl': ('d776c72125156b5dd3eb59768409401e28c8a52a3a619cd3b9f02c10a156fda6', 3699072),
  'driving_warp_1928x1208_tinygrad.pkl': ('a3f13ed12e087817a86afd48b2496c66c4f61a1925065b676b2945e81fabaacd', 7924864),
  'big_driving_warp_1344x760_tinygrad.pkl': ('f1689356ff8e516f87e3d75f6b53e66953a11ee5a97e859b4808c9a16bfe671b', 3677806),
  'big_driving_warp_1928x1208_tinygrad.pkl': ('56cc9690e0e9fb719323d2c6646c1305e8bc6bbdfdc807724a605a0d0a37554b', 7904366),
}


def model_fidx(params):
  try:
    value = params.get('ModelFidx', return_default=True)
  except Exception:
    return 3
  return value if type(value) is int and 1 <= value <= 6 else 3


def versioned_label(label, revision):
  family, separator, attribution = label.partition('(')
  return f'{family.rstrip()}-{revision}{separator}{attribution}'


@lru_cache(maxsize=1)
def catalog():
  entries = json.loads((library.DIRECTORY / 'sunnypilot.json').read_bytes())
  entries[ETCW_CHOICE] = {**entries[ETCW], 'name': versioned_label(LAT2V_NAME, ETCW_REVISION), 'source_key': ETCW}
  # Same immutable file, different camera pipeline. Never collapse this ID to the stock worker.
  entries[ETCW_TW] = {**entries[ETCW], 'name': 'ETCW Driving Full View TW (Experimental)', 'weight_key': ETCW, 'camera_view': 'sides'}
  entries[ETCW_DUAL] = {**entries[ETCW], 'name': 'ETCW Driving Full View TW Dual (Experimental)',
                        'weight_key': ETCW, 'camera_view': 'dual'}
  entries[ETCW_FOVEATED] = {**entries[ETCW], 'name': 'ETCW Driving Foveated TW 2144 (Experimental)',
                            'weight_key': ETCW, 'camera_view': 'etcw2144'}
  entries.update(op10.MODELS)
  return entries


def requires_camera_pair(key):
  return key in op10.MODELS or 'camera_view' in catalog()[key]


def directory():
  return library.storage() / 'model-observer' / 'sunnypilot'


def warp_directory():
  return directory() / 'warps'


def model_file(key):
  return directory() / (catalog()[key]['sha256'] + '.pkl')


def runtime():
  return directory() / RUNTIME_REF


def digest(path):
  with path.open('rb') as f:
    return hashlib.file_digest(f, 'sha256').hexdigest()


def download(url, sha, path, offroad, limit, progress=None, name=None, size=None):
  name = name or path.name
  if path.is_file():
    notify(progress, 'verifying', name)
    if digest(path) == sha:
      return
  path.parent.mkdir(parents=True, exist_ok=True)
  with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
    temp = Path(f.name)
  try:
    notify(progress, 'connecting', name)
    with urllib.request.urlopen(url, timeout=45) as src, temp.open('wb') as dst:
      actual = copy_download(src, dst, offroad, limit, name, progress, size)
    if actual != sha or not offroad():
      raise ValueError('Model verification failed')
    temp.replace(path)
  finally:
    temp.unlink(missing_ok=True)


def install_runtime(offroad, progress=None, *, official=False):
  target = directory() / op10.RUNTIME if official else runtime()

  def ready(path):
    return (path / 'tinygrad/__init__.py').is_file() and (not official or (path / 'examples/openpilot/helpers.py').is_file())

  if ready(target):
    return
  if official and target.exists():
    raise ValueError('Incomplete openpilot 1.0 runtime')
  ref, sha = (op10.RUNTIME, op10.RUNTIME_SHA) if official else (RUNTIME_REF, RUNTIME_SHA)
  owner = 'tinygrad' if official else 'sunnypilot'
  archive = directory() / (ref + '.zip')
  download(f'https://codeload.github.com/{owner}/tinygrad/zip/' + ref, sha, archive, offroad, 25 << 20, progress, 'tinygrad.zip')
  notify(progress, 'installing', 'tinygrad')
  prefix = f'tinygrad-{ref}/'
  with tempfile.TemporaryDirectory(dir=directory()) as tmp:
    dest = Path(tmp) / 'runtime'
    with zipfile.ZipFile(archive) as z:
      for info in z.infolist():
        if info.is_dir() or not (info.filename.startswith(prefix + 'tinygrad/') or
                                 (official and info.filename == prefix + 'examples/openpilot/helpers.py')):
          continue
        if not offroad():
          raise ValueError('Installation interrupted')
        out = dest / info.filename.removeprefix(prefix)
        if not out.resolve().is_relative_to(dest.resolve()):
          raise ValueError('Invalid runtime path')
        out.parent.mkdir(exist_ok=True, parents=True)
        reserve_space(out.parent, info.file_size)
        with z.open(info) as src, out.open('wb') as dst:
          shutil.copyfileobj(src, dst)
    if not offroad() or not ready(dest):
      raise ValueError('Missing tinygrad runtime')
    try:
      dest.rename(target)
    except OSError:
      if not ready(target):
        raise


def prefs(boot=False):
  value = library.read_json(directory() / ('boot.json' if boot else 'selection.json'))
  if boot and value.get('boot') != library.boot_id():
    return {}
  return value


def warp_url(sha, size):
  body = json.dumps({'operation': 'download', 'transfers': ['basic'], 'objects': [{'oid': sha, 'size': size}]}).encode()
  request = urllib.request.Request('https://huggingface.co/sunnypilot/sunnypilot-lfs.git/info/lfs/objects/batch', data=body,
                                   headers={'Content-Type': 'application/vnd.git-lfs+json', 'Accept': 'application/vnd.git-lfs+json'})
  with urllib.request.urlopen(request, timeout=30) as resp:
    obj, = json.loads(resp.read(65536))['objects']
  href = obj['actions']['download']['href']
  if obj['oid'] != sha or obj['size'] != size or not href.startswith('https://'):
    raise ValueError('Unexpected camera warp manifest')
  return href


def prepare_catalog_model(big, key, offroad, progress=None):
  entry = catalog()[key]
  if entry['big'] != big or not offroad():
    raise ValueError('Park before selecting a model')
  if key in op10.MODELS:
    return op10.install(key, offroad, progress)
  install_runtime(offroad, progress)
  for name, (sha, size) in WARPS.items():
    if 'camera_view' not in entry and name.startswith('big_') == big:
      path = warp_directory() / name
      notify(progress, 'verifying', name)
      if not path.is_file() or digest(path) != sha:
        notify(progress, 'connecting', name)
        download(warp_url(sha, size), sha, path, offroad, size, progress, name, size)
  download(entry['url'], entry['sha256'], model_file(key), offroad, 3 << 30, progress, entry['name'])
  if not offroad():
    raise ValueError('Park before selecting a model')


_choice_lock = threading.Lock()


@contextmanager
def _model_lock(lock, filename, blocking):
  if not lock.acquire(blocking=blocking):
    raise BlockingIOError('Another model selection is in progress')
  try:
    path = directory() / filename
    try:
      safe = path.resolve() == library.storage().resolve() / 'model-observer' / 'sunnypilot' / filename
    except (OSError, RuntimeError):
      safe = False
    if not safe:
      raise ValueError('Invalid model lock path')
    directory().mkdir(parents=True, exist_ok=True)
    with path.open('a') as handle:
      if os.name == 'posix':
        import fcntl
        fcntl.flock(handle, fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB))
      yield
  finally:
    lock.release()


def choice_lock():
  """Admit one model change across native UI and web without queuing a stale choice."""
  return _model_lock(_choice_lock, '.choice.lock', False)


def model_items():
  from openpilot.common import internal_models as internal
  return ([(False, key, model[0]) for key, model in internal.MODELS.items()]
          + [(True, key, model['name']) for key, model in library.available().items()]
          + [(row['big'], key, row['name']) for key, row in reversed(catalog().items())])


def parked(params):
  # Forced offroad can be entered with ignition on. It is not permission to change models.
  try:
    return (params is not None and params.get_bool('IsOffroad') and
            not any(params.get_bool(k) for k in ('IsOnroad', 'IsEngaged', 'ForceOffroad', 'ForceOffroadActive', 'ForceOffroadObserver')))
  except Exception:
    return False


def selection(boot=False):
  from openpilot.common import internal_models
  data = prefs(boot)
  defaults = library.effective_id() if boot else library.preferences()['selected']
  small, big = data.get('small'), data.get('big')

  def valid(key, large, base):
    return isinstance(key, str) and (key in base or catalog().get(key, {}).get('big') is large)

  return {'small': small if valid(small, False, internal_models.MODELS) else 'cd210',
          'large': big if valid(big, True, library.available()) else defaults,
          'primary': 'internal' if data.get('primary') == 'internal' else 'auto'}


def freeze_boot():
  # A single atomic snapshot, independent of the live library. Never refresh on a process restart.
  with library.library_lock():
    if not prefs(True):
      chosen = selection()
      library.atomic_json(directory() / 'boot.json', {'boot': library.boot_id(), 'small': chosen['small'],
                                                      'big': chosen['large'], 'primary': chosen['primary']})


def available(field, value):
  if not isinstance(value, str):
    return False
  if field == 'primary':
    return value in ('auto', 'internal')
  return field in ('small', 'large') and any(key == value and big == (field == 'large') for big, key, _ in model_items())


def legacy_model(key):
  from openpilot.selfdrive.modeld.big_model import BigModelManifest
  entry = library.available()[key]
  return BigModelManifest.from_dict(entry['egpu'], entry['manifest_url'])


def legacy_path(key):
  from openpilot.selfdrive.modeld import precompiled_model
  model = legacy_model(key)
  # Never make the observer reset, retry or activate an artifact rejected by the driving stack.
  live = library.storage() / 'precompiled' / model.sha256
  if (live / 'rejected').exists():
    raise ValueError('External model blocked')
  # The precompiled worker writes failure metadata beside the pickle. Never hand
  # it a live path, even if the existing driving cache contains the same weights.
  root = directory() / 'precompiled' / model.sha256
  expected = library.storage().resolve() / 'model-observer' / 'sunnypilot' / 'precompiled' / model.sha256
  if root.resolve() != expected:
    raise ValueError('Invalid observer cache path')
  path = precompiled_model.installed(model, directory())
  if path is None:
    return None
  if path.resolve() != expected / 'model.pkl':
    raise ValueError('Invalid observer model path')
  manifest = library.read_json(root / 'installed.json')
  if (digest(path) == model.sha256 and (root / 'runtime.tar.gz').is_file() and
      digest(root / 'runtime.tar.gz') == manifest.get('runtime', {}).get('sha256')):
    return path
  return None


def choose(field, value, offroad, progress=None, *, expected=None):
  from openpilot.common import internal_models
  if not available(field, value) or not offroad():
    raise ValueError('Invalid model or device state')
  with choice_lock():
    if expected is not None and expected != selection()[field]:
      raise ValueError('Selection changed since confirmation')
    if field != 'primary':
      if value in catalog():
        prepare_catalog_model(field == 'large', value, offroad, progress)
      elif field == 'small':
        internal_models.prepare(value, offroad, progress)
      else:
        from openpilot.selfdrive.modeld import precompiled_model
        notify(progress, 'verifying', value)

        def report(received, size):
          if not offroad():
            raise ValueError('Interrupted')
          notify(progress, 'downloading', value, received, size)

        if legacy_path(value) is None:
          if not offroad():
            raise ValueError('Interrupted')
          model = legacy_model(value)
          reserve_space(directory(), model.size)
          precompiled_model.ensure_precompiled(model, directory(), report)
          if legacy_path(value) is None:
            raise ValueError('External model verification failed')
    with library.library_lock():
      updated = {**prefs(), 'big' if field == 'large' else field: value}
      if not offroad():
        raise ValueError('Offroad state changed')
      library.atomic_json(directory() / 'selection.json', updated)


if __name__ == '__main__':
  freeze_boot()
