import hashlib
import io
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from openpilot.common import big_model_catalog as legacy, internal_models as internal, sunny_models as models
from openpilot.selfdrive.modeld import model_observer as observer
from openpilot.selfdrive.ui.lib.model_choices import ModelChoices


@pytest.fixture(autouse=True)
def storage(tmp_path, monkeypatch):
  monkeypatch.setenv('CARROT_BIG_MODEL_DIR', str(tmp_path))
  monkeypatch.setattr(models.urllib.request, 'urlopen', lambda *a, **kw: pytest.fail('Unexpected network'))
  monkeypatch.setattr(legacy, 'boot_id', lambda: 'one')


def test_independent_boot_profiles_and_source_manifest(monkeypatch):
  assert len(models.model_items()) == 147
  assert len({row['sha256'] for row in models.catalog().values()}) == 105
  assert len({key for _, key, _ in models.model_items()}) == 147
  assert all(row['url'].startswith('https://') and len(bytes.fromhex(row['sha256'])) == 32 for row in models.catalog().values())
  assert models.model_file(models.ETCW_FOVEATED) == models.model_file(models.ETCW)
  assert models.legacy_model('n16').sha256 == legacy.catalog()['n16']['egpu']['sha256']
  legacy.select('light-speed')
  legacy.freeze_boot()
  models.freeze_boot()
  old = models.selection(True)
  assert old == {'small': 'cd210', 'large': 'light-speed', 'primary': 'auto'}
  monkeypatch.setattr(models, 'prepare_catalog_model', lambda *a: None)
  small = next(key for key, row in models.catalog().items() if not row['big'])
  for field, value in (('large', models.ETCW_DUAL), ('primary', 'internal'), ('small', small)):
    models.choose(field, value, lambda: True)
  models.freeze_boot()
  assert models.selection(True) == old
  assert models.selection() == {'small': small, 'large': models.ETCW_DUAL, 'primary': 'internal'}
  assert legacy.preferences()['selected'] == legacy.effective_id() == 'light-speed'
  monkeypatch.setattr(legacy, 'boot_id', lambda: 'two')
  models.freeze_boot()
  assert models.selection(True) == models.selection()
  models.choose('small', 'cd210', lambda: True)
  assert models.selection(True)['small'] == small
  assert models.selection()['large'] == models.ETCW_DUAL


@pytest.mark.parametrize('field,value', [('small', 'n16'), ('primary','external'), ('small','../key'),
                                         ('large','md-v3'), ('large','rebel'), ('small', models.ETCW), ('large','lat2v')])
def test_wrong_role_or_retired(field, value):
  with pytest.raises(ValueError):
    models.choose(field, value, lambda: True)
  assert not models.prefs()


@pytest.mark.parametrize('block', ['IsEngaged', 'IsOnroad', 'ForceOffroad', 'ForceOffroadActive', 'ForceOffroadObserver'])
def test_native_and_server_fail_closed(block):
  params = SimpleNamespace(get_bool=lambda k: k in ('IsOffroad', block))
  selector = ModelChoices(params)
  assert len(selector.options('small')) == 85 and len(selector.options('large')) == 62
  assert not selector.enabled() and not models.parked(None)
  selector.choose('primary', 'internal')
  assert not models.prefs()


def test_no_stale_choice_on_transition_or_contention():
  models.choose('primary', 'internal', lambda: True)
  with pytest.raises(ValueError):
    models.choose('primary', 'auto', iter([True, False]).__next__)
  with models.choice_lock(), pytest.raises(BlockingIOError):
    models.choose('primary', 'auto', lambda: True)
  assert models.selection()['primary'] == 'internal'


def test_corrupt_state_reverts_to_stock():
  legacy.atomic_json(models.directory() / 'selection.json', {'small': [], 'big':'md-v3', 'primary': {}})
  models.freeze_boot()
  assert models.selection(True) == {'small':'cd210', 'large':'n16', 'primary':'auto'}


def test_pinned_download_reuse_invalid_content_and_interrupt(monkeypatch, tmp_path):
  path = tmp_path / 'file'
  path.write_bytes(b'preserved')
  target = b'A' * (1024 * 1024 + 1)
  digest = hashlib.sha256(target).hexdigest()
  data = [b'bad', target, target]

  def response(*args, **kwargs):
    stream = io.BytesIO(data.pop(0))
    stream.headers = {}
    return stream

  monkeypatch.setattr(models.urllib.request, 'urlopen', response)
  for parked in (lambda: True, iter([True, False]).__next__):
    with pytest.raises(ValueError):
      models.download('https://example.test', digest, path, parked, len(target))
    assert path.read_bytes() == b'preserved'
  stages = []
  for _ in range(2):
    models.download('https://example.test', digest, path, lambda: True, len(target), lambda *args: stages.append(args))
  assert path.read_bytes() == target and not data and stages[-1][0] == 'verifying'
  assert [x[2] for x in stages if x[0] == 'downloading'] == [0, 1 << 20, len(target)]


def test_compile_only_verified_graph(monkeypatch):
  key = 'rebel'
  monkeypatch.setattr(internal, 'verify', lambda path, oid: path.is_file())
  with pytest.raises(ValueError):
    internal.compile_verified(key)
  internal.directory().mkdir(parents=True)
  internal.artifact(key, '.onnx').write_bytes(b'graph')

  def compile_model(cmd, *, cwd, check, env):
    assert cmd[-1] == 'sunny_internal_model' and env['SUNNY_COMPILE_INTERNAL'] == key and check
    result = internal.artifact(key, '.pkl')
    Path(str(result) + '.chunkmanifest').write_text('2')
    Path(str(result) + '.chunk01of02').write_bytes(b'compiled')
    Path(str(result) + '.chunk02of02').touch()

  monkeypatch.setattr(internal.subprocess, 'run', compile_model)
  internal.prepare(key, lambda: True)
  assert internal.compile_verified(key) == internal.artifact(key, '.pkl')


@pytest.mark.parametrize('role,usb,expected', [('auto', True, ['n16','rebel','cd210']),
                                              ('auto', False, ['rebel','cd210']), ('internal', True, ['rebel','cd210'])])
def test_isolated_probe_fallback(monkeypatch, role, usb, expected):
  calls, closed = [], []

  def create(key, width, height):
    calls.append(key)
    if key == 'n16':
      raise TimeoutError()
    output = np.full((1, 33, 15), np.nan if key == 'rebel' else 0.)
    return SimpleNamespace(run=lambda *args: {'plan': output}, close=lambda: closed.append(key))

  monkeypatch.setattr(observer, 'create', create)
  result = observer.observe({'primary':role, 'large':'n16', 'small':'rebel'}, lambda: True, usb, (1344,760))
  assert result['id'] == 'cd210' and result['passed'] and len(result['ms']) == 3
  assert [r['id'] for r in result['failures']] == expected[:-1]
  assert calls == expected and closed == ['rebel','cd210']
  assert not (legacy.storage() / 'selection.json').exists()


def test_legacy_probe_never_opens_or_marks_the_live_artifact(monkeypatch):
  from openpilot.selfdrive.modeld import precompiled_model, precompiled_runner
  model = models.legacy_model('n16')
  live = legacy.storage() / 'precompiled' / model.sha256
  live.mkdir(parents=True)
  (live / 'boot_validation.json').write_text('preserve')
  (live / 'model.pkl').write_bytes(b'live artifact')
  sandbox = models.directory() / 'precompiled' / model.sha256
  roots = []

  def installed(_model, root):
    roots.append(root)
    path = root / 'precompiled' / model.sha256 / 'model.pkl'
    return path if path.exists() else None

  monkeypatch.setattr(precompiled_model, 'installed', installed)
  assert models.legacy_path('n16') is None
  sandbox.mkdir(parents=True)
  (sandbox / 'model.pkl').write_bytes(b'observer artifact')
  (sandbox / 'runtime.tar.gz').write_bytes(b'runtime')
  legacy.atomic_json(sandbox / 'installed.json', {'runtime': {'sha256': 'runtime-sha'}})
  monkeypatch.setattr(models, 'digest', lambda p: model.sha256 if p.name == 'model.pkl' else 'runtime-sha')

  def fail(_width, _height, path):
    (path.parent / 'boot_validation.json').unlink(missing_ok=True)
    (path.parent / 'rejected').touch()
    raise RuntimeError('Failed to load')

  monkeypatch.setattr(precompiled_runner, 'PrecompiledModelState', fail)
  with pytest.raises(RuntimeError, match='Failed to load'):
    observer.create('n16', 1344, 760)
  assert roots == [models.directory()] * 2
  assert (sandbox / 'rejected').exists() and not (live / 'rejected').exists()
  assert (live / 'boot_validation.json').read_text() == 'preserve'
  (live / 'rejected').touch()
  with pytest.raises(ValueError, match='blocked'):
    models.legacy_path('n16')


def test_observer_link_to_driving_cache_is_rejected():
  live = legacy.storage() / 'precompiled'
  live.mkdir()
  models.directory().mkdir(parents=True)
  (models.directory() / 'precompiled').symlink_to(live, target_is_directory=True)
  with pytest.raises(ValueError, match='cache path'):
    models.legacy_path('n16')


@pytest.mark.parametrize('shape', [(1, 33, 3), (1, 33, 16), (33, 15), (1, 32, 15)])
def test_partial_and_overlong_plans_fail(monkeypatch, shape):
  runner = SimpleNamespace(run=lambda *_: {'plan': np.ones(shape)})
  monkeypatch.setattr(observer, 'create', lambda *_: runner)
  with pytest.raises(ValueError, match='plan'):
    observer.exercise('cd210', 1344, 760, lambda: True)


@pytest.mark.parametrize('problem', ['empty', 'unknown', 'can', 'line', 'invalid', 'stale', 'future', 'none'])
def test_ignition_state_requires_fresh_known_off_on_every_board(problem):
  class Bus(dict):
    valid = {'pandaStates': problem != 'invalid'}
    logMonoTime = {'pandaStates': 1_000_000_000}

  def row(kind=1, can=False, line=False):
    return SimpleNamespace(pandaType=kind, ignitionCan=can, ignitionLine=line)
  states = Bus(pandaStates=[] if problem == 'empty' else [row(), row(0 if problem == 'unknown' else 1, problem == 'can', problem == 'line')])
  now = 1_000_000_000 + {'stale': 500_000_001, 'future': -1}.get(problem, 20_000_000)
  assert observer.ignition_off(states, 0, now) == (problem == 'none')


def test_lost_ignition_confirmation_stops_blocked_worker(monkeypatch):
  signals = []
  def stop():
    raise observer.IgnitionUnavailable()
  monkeypatch.setattr(observer, 'ignition_monitor', lambda: stop)
  child = SimpleNamespace(pid=12345, poll=lambda: None, wait=lambda **kw: signals.append('reaped'))
  monkeypatch.setattr(observer.subprocess, 'Popen', lambda *a, **kw: child)
  monkeypatch.setattr(observer.os, 'killpg', lambda pid, sig: signals.append((pid, sig)))
  with pytest.raises(observer.IgnitionUnavailable):
    observer.probe('next', lambda: True)
  assert signals == [(12345, observer.signal.SIGKILL), 'reaped']


def test_stale_native_confirmation_rejected_inside_lock():
  models.choose('primary', 'internal', lambda: True)
  with pytest.raises(ValueError, match='confirmation'):
    models.choose('primary', 'auto', lambda: True, expected='auto')
  assert models.selection()['primary'] == 'internal'


@pytest.mark.parametrize('header', ['', '200'])
def test_short_storage_preserves_prior_artifact(monkeypatch, tmp_path, header):
  from openpilot.common import model_download
  target = tmp_path / 'cached'
  target.write_bytes(b'previous')
  source = io.BytesIO(bytes(200))
  source.headers = {'Content-Length': header}
  monkeypatch.setattr(models.urllib.request, 'urlopen', lambda *a, **kw: source)
  disk = SimpleNamespace(total=10_000_000_000, free=200_000_000 + (256 << 20) + 100)
  monkeypatch.setattr(model_download.shutil, 'disk_usage', lambda _: disk)
  with pytest.raises(OSError, match='Insufficient storage'):
    models.download('https://example.test', hashlib.sha256(bytes(200)).hexdigest(), target, lambda: True, 200)
  assert target.read_bytes() == b'previous' and list(tmp_path.iterdir()) == [target]


def test_mac_lat2v3_is_a_separate_large_preview_and_does_not_change_defaults():
  selector = ModelChoices(SimpleNamespace(get_bool=lambda k: k == 'IsOffroad'))
  key = 'jetlink-eaa9ced0ec733f4cb79b105ff5ac8c02f6fa87d86c5ad69734c36dbc94c76f2c'
  assert selector.options('large')[key] == 'Lat2V-3 R3 (Mac JetLink) · Preview'
  assert key not in selector.options('small')
  assert selector.options('large')[models.ETCW_CHOICE] == 'lat2v-2(Nvidia)'
  assert selector.current == dict(small='cd210', large=legacy.DEFAULT, primary='auto', mode='stock')
