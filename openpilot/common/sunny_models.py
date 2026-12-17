"""Immutable sunnypilot selector snapshot and offroad installation for both accelerators."""
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile
import threading
import time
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


def verify_runtime(*, official=False):
  """Check installed code against the pinned archive before adding it to sys.path."""
  ref, sha = (op10.RUNTIME, op10.RUNTIME_SHA) if official else (RUNTIME_REF, RUNTIME_SHA)
  archive = directory() / (ref + '.zip')
  root = directory() / ref
  if digest(archive) != sha or root.is_symlink():
    raise ValueError('Unverified model runtime')
  prefix = f'tinygrad-{ref}/'
  expected = set()
  with zipfile.ZipFile(archive) as package:
    for item in package.infolist():
      if item.is_dir() or not (item.filename.startswith(prefix + 'tinygrad/') or
                               (official and item.filename == prefix + 'examples/openpilot/helpers.py')):
        continue
      path = root / item.filename.removeprefix(prefix)
      expected.add(path)
      if path.stat().st_size != item.file_size or path.read_bytes() != package.read(item):
        raise ValueError('Modified model runtime')
  for path in root.rglob('*'):
    if path.is_symlink() or (path.is_file() and path not in expected and '__pycache__' not in path.parts):
      raise ValueError('Unexpected model runtime file')


def install_runtime(offroad, progress=None, *, official=False):
  target = directory() / op10.RUNTIME if official else runtime()

  def ready(path):
    return (path / 'tinygrad/__init__.py').is_file() and (not official or (path / 'examples/openpilot/helpers.py').is_file())

  if official and target.exists() and not ready(target):
    raise ValueError('Incomplete openpilot 1.0 runtime')
  ref, sha = (op10.RUNTIME, op10.RUNTIME_SHA) if official else (RUNTIME_REF, RUNTIME_SHA)
  owner = 'tinygrad' if official else 'sunnypilot'
  archive = directory() / (ref + '.zip')
  download(f'https://codeload.github.com/{owner}/tinygrad/zip/' + ref, sha, archive, offroad, 25 << 20, progress, 'tinygrad.zip')
  if ready(target):
    verify_runtime(official=official)
    return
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
          + [(row['big'], key, row['name']) for key, row in reversed(catalog().items())]
          + [(True, key, row['name']) for key, row in jetlink_models().items() if jetlink_only(key)])


def parked(params):
  # Forced offroad can be entered with ignition on. It is not permission to change models.
  try:
    return (params is not None and params.get_bool('IsOffroad') and
            not any(params.get_bool(k) for k in ('IsOnroad', 'IsEngaged', 'ForceOffroad', 'ForceOffroadActive', 'ForceOffroadObserver')))
  except Exception:
    return False


def _selection(data, boot):
  from openpilot.common import internal_models
  small, big = data.get('small'), data.get('big')

  def valid(key, large, base):
    return isinstance(key, str) and (key in base or catalog().get(key, {}).get('big') is large)

  if not valid(big, True, library.available()) and not (isinstance(big, str) and jetlink_only(big) and big in jetlink_models()):
    big = library.effective_id() if boot else library.preferences()['selected']
  return {'small': small if valid(small, False, internal_models.MODELS) else 'cd210', 'large': big,
          'primary': data.get('primary') if data.get('primary') in ('internal', 'jetlink') else 'auto'}


def selection(boot=False):
  return _selection(prefs(boot), boot)


def driving_enabled(boot=False):
  # Older selections are observer preferences, never implicit permission to drive.
  return prefs(boot).get('mode') == 'drive'


def _profile(data):
  return {'small': data.get('small'), 'large': data.get('big'), 'primary': data.get('primary')}


def drive_selection():
  """Read only the complete, validated snapshot made at launch. No live preferences."""
  data = prefs(True)
  if data.get('mode') == 'drive':
    try:
      chosen = _profile(data)
      if all(available(field, key) for field, key in chosen.items()) and supported_transport(chosen):
        return chosen
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
      pass
  return None


JETLINK_CINQUE_V3 = 'sunny-28-13-7559a5d378'
JETLINK_SPEC_DIR = library.DIRECTORY
JETLINK_ASSET = 'cinque-v3-jetlink.json'


def jetlink_only(key):
  return isinstance(key, str) and key.startswith('jetlink-')


@lru_cache(maxsize=1)
def jetlink_registry():
  document = library.read_json(JETLINK_SPEC_DIR / 'jetlink-models-reviewed.json')
  rows = document.get('models', [])
  return rows if isinstance(rows, list) else []


def jetlink_models():
  return {r['id']: r for r in jetlink_registry() if r.get('status') == 'reviewed'}


def jetlink_spec(chosen):
  if not chosen or chosen.get('primary') != 'jetlink':
    return None
  key = chosen.get('large')
  if key == JETLINK_CINQUE_V3:
    pin = library.read_json(JETLINK_SPEC_DIR / JETLINK_ASSET)
    identity = ('404a18cfd86d29637d20c697dfde245bb47c666ae016730ab674c65f4d1e1aa4', 766354845)
  elif key in jetlink_models():
    row = jetlink_models()[key]
    pin = row.get('spec', {})
    identity = (row['sha256'], row['nbytes'])
  else:
    return None
  if (pin.get('sha256'), pin.get('nbytes')) != identity:
    return None
  return pin


def supported_transport(chosen):
  if chosen.get('primary') == 'jetlink':
    return jetlink_spec(chosen) is not None
  return chosen.get('primary') != 'auto' or not jetlink_only(chosen.get('large'))


def use_legacy_external():
  chosen = drive_selection()
  return chosen is None or (chosen['primary'] == 'auto' and chosen['large'] not in catalog() and chosen['large'] == library.effective_id())


def freeze_boot():
  with library.library_lock():
    if not prefs(True):
      data = prefs()
      chosen = _selection(data, False)
      armed = data.get('mode') == 'drive' and chosen == _profile(data) and supported_transport(chosen)
      library.atomic_json(directory() / 'boot.json', {'boot': library.boot_id(), 'small': chosen['small'],
                                                      'big': chosen['large'], 'primary': chosen['primary'],
                                                      'mode': 'drive' if armed else 'stock'})


def _compiled_digest(path):
  from openpilot.common.file_chunker import open_file_chunked
  with open_file_chunked(path) as stream:
    return hashlib.file_digest(stream, 'sha256').hexdigest()


def prepare_internal():
  from openpilot.common import internal_models as internal
  chosen = drive_selection()
  if chosen and (key := chosen['small']) in internal.MODELS and key != 'cd210':
    with library.library_lock():
      marker = internal.directory() / 'driving.json'
      marker.unlink(missing_ok=True)
      path = internal.compile_verified(key)
      library.atomic_json(marker, {'boot': library.boot_id(), 'key': key, 'sha256': _compiled_digest(path)})


def compiled_internal(key):
  from openpilot.common import internal_models as internal
  marker = library.read_json(internal.directory() / 'driving.json')
  path = internal.artifact(key, '.pkl')
  if marker.get('boot') != library.boot_id() or marker.get('key') != key or marker.get('sha256') != _compiled_digest(path):
    raise ValueError('No verified internal model for this boot')
  return path


# A short-lived modeld heartbeat, independent of requested and installed models.
# Never write to persistent storage from the camera loop.
STATUS = Path('/dev/shm/carrot-driving-model.json')


def drive_status():
  data = library.read_json(STATUS)
  try:
    if (data['boot'] == library.boot_id() and type(data['pid']) is int and data['pid'] > 0 and
        data['state'] in ('running', 'fallback', 'loading') and 0 <= time.monotonic() - data['at'] < 3. and
        isinstance(data['id'], str) and isinstance(data['reason'], str)):
      os.kill(data['pid'], 0)
      return {key: data[key] for key in ('state', 'id', 'reason')}
  except (KeyError, TypeError, OverflowError, OSError):
    pass
  return {}


class DriveStatus:
  def __init__(self):
    self.boot = library.boot_id()
    self.last = None
    self.next_write = 0.

  def report(self, state, key='', reason=''):
    now = time.monotonic()
    if self.last == (state, key, reason) and now < self.next_write:
      return
    self.last = (state, key, reason)
    self.next_write = now + .5
    try:
      library.atomic_json(STATUS, dict(state=state, id=key, reason=reason, at=now, pid=os.getpid(), boot=self.boot))
    except OSError:
      pass  # Telemetry is optional.


def available(field, value):
  if not isinstance(value, str):
    return False
  if field == 'mode':
    return value in ('stock', 'drive')
  if field == 'primary':
    return value in ('auto', 'internal', 'jetlink')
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


def valid_park_profile(chosen):
  return (isinstance(chosen, dict) and chosen.keys() == {'small', 'large', 'primary'}
          and all(available(field, value) for field, value in chosen.items()) and supported_transport(chosen))


class ModelNotPrepared(ValueError):
  pass


def verify_park_profile(chosen):
  """Read-only validation. Never fetch, compile, or probe while ignition is on."""
  from openpilot.common import internal_models
  if not valid_park_profile(chosen):
    raise ValueError('Invalid next-boot profile')
  small, big, primary = (chosen[key] for key in ('small', 'large', 'primary'))

  def require_hash(path, sha):
    if digest(path) != sha:
      raise ModelNotPrepared('Model file failed verification')

  def verify_catalog(key, large):
    entry = catalog()[key]
    official = key in op10.MODELS
    verify_runtime(official=official)
    require_hash(model_file(key), entry['sha256'])
    if official:
      for name, (sha, _) in op10.WARPS.items():
        if not name.startswith('big_'):
          require_hash(op10.warp_dir(directory()) / name, sha)
    elif 'camera_view' not in entry:
      for name, (sha, _) in WARPS.items():
        if name.startswith('big_') == large:
          require_hash(warp_directory() / name, sha)

  try:
    if small in catalog():
      verify_catalog(small, False)
    elif small != 'cd210' and not internal_models.verify(internal_models.artifact(small, '.onnx'), internal_models.MODELS[small][1]):
      raise ModelNotPrepared('Internal model not prepared')
    if primary == 'auto':
      if big in catalog():
        verify_catalog(big, True)
      elif legacy_path(big) is None:
        raise ModelNotPrepared('USB model not prepared')
    # JetLink loads the pinned model on the peer; the existing handshake verifies it.
  except (OSError, ValueError, zipfile.BadZipFile) as exc:
    raise ModelNotPrepared('Prepare or repair model files first') from exc


def save_park_profile(chosen, expected, park_allowed, *, mode='drive'):
  """Save the next boot's mode without touching this boot's snapshot."""
  if ((mode == 'drive' and not valid_park_profile(chosen))
      or (mode == 'stock' and chosen is not None) or mode not in ('stock', 'drive')):
    raise ValueError('Invalid next-boot profile')
  with choice_lock(), library.library_lock(blocking=False):
    pending = prefs()
    current = {**_selection(pending, False), 'mode': 'drive' if pending.get('mode') == 'drive' else 'stock'}
    if expected != current or not prefs(True):
      raise ValueError('Selection changed or current boot not frozen')
    if not park_allowed():
      raise ValueError('Park state changed')
    updated = {**pending, 'mode': mode}
    if mode == 'drive':
      updated.update(small=chosen['small'], big=chosen['large'], primary=chosen['primary'])
    library.atomic_json(directory() / 'selection.json', updated, durable=True)


def choose(field, value, offroad, progress=None, *, expected=None):
  from openpilot.common import internal_models
  if not available(field, value) or not offroad():
    raise ValueError('Invalid model or device state')
  with choice_lock():
    restore = field == 'mode' and value == 'stock'
    pending = prefs()
    if not (restore and expected is None):
      current = {**_selection(pending, False), 'mode': 'drive' if pending.get('mode') == 'drive' else 'stock'}
      if (current['mode'] == 'drive' or field == 'mode') and not isinstance(expected, dict):
        raise ValueError('Confirm the complete driving profile')
      if expected is not None and expected != (current if isinstance(expected, dict) else current[field]):
        raise ValueError('Selection changed since confirmation')
    if not restore:
      proposed = {k: current[k] for k in ('small', 'large', 'primary')}
      if field in proposed:
        proposed[field] = value
      if (current['mode'] == 'drive' or field == 'mode') and not supported_transport(proposed):
        raise ValueError('Selected large model does not support this transport')
    if field in ('small', 'large'):
      if field == 'large' and (jetlink_only(value) or jetlink_spec(proposed)):
        pass  # Only the peer installs/prepares the exact ONNX.
      elif value in catalog():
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
      if pending != prefs() or (not restore and _selection(pending, False) != {k: current[k] for k in ('small', 'large', 'primary')}):
        raise ValueError('Selection changed since confirmation')
      updated = {**pending, 'big' if field == 'large' else field: value}
      if field == 'mode' and value == 'drive':
        updated.update(small=current['small'], big=current['large'], primary=current['primary'])
      if not offroad():
        raise ValueError('Offroad state changed')
      library.atomic_json(directory() / 'selection.json', updated)


if __name__ == '__main__':
  import argparse
  parser = argparse.ArgumentParser()
  parser.add_argument('--prepare-internal', action='store_true')
  if parser.parse_args().prepare_internal:
    prepare_internal()
  else:
    freeze_boot()
