import asyncio
from threading import Event
from types import SimpleNamespace

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from openpilot.selfdrive.carrot.server import driving_models as api
from openpilot.selfdrive.carrot.server.config import WEB_DIR


@pytest.mark.parametrize('parked', [False, True])
def test_web_selector(tmp_path, monkeypatch, parked):
  monkeypatch.setenv('CARROT_BIG_MODEL_DIR', str(tmp_path))
  monkeypatch.setattr(api.models, 'STATUS', tmp_path / 'live.json')
  params = SimpleNamespace(get_bool=lambda key: parked and key == 'IsOffroad')
  monkeypatch.setattr(api, 'device_params', lambda: params)
  app = web.Application()
  api.register(app)
  app.router.add_static('/', WEB_DIR)

  async def exercise():
    async with TestClient(TestServer(app, host='127.0.0.1')) as client:
      page = await client.get('/driving-models.html')
      script = '/src/features/tools/driving_models.js'
      assert page.status == 200 and script in await page.text()
      module = await client.get(script)
      assert module.status == 200 and 'javascript' in module.content_type
      response = await client.get('/api/driving-models/catalog')
      rows = (await response.json())['models']
      assert len(rows) == 147 and all(row['id'] != 'md-v3' for row in rows)
      assert sum(row['jetlink'] for row in rows) == 28
      assert sum(row['jetlinkOnly'] for row in rows) == 26
      sha = 'eaa9ced0ec733f4cb79b105ff5ac8c02f6fa87d86c5ad69734c36dbc94c76f2c'
      lat2v3, = [row for row in rows if row['id'] == 'jetlink-' + sha]
      assert lat2v3['name'] == 'Lat2V-3 R3 (Mac JetLink) · Preview'
      assert lat2v3['size'] == 'large' and lat2v3['source'] == 'JetLink'
      assert lat2v3['jetlink'] and lat2v3['jetlinkOnly'] and lat2v3['sha256'] == sha
      status = '/api/driving-models/status'
      change = '/api/driving-models/selection'
      data = await (await client.get(status)).json()
      assert data['offroad'] is parked and data['observationOnly'] is False and data['boot'] is None
      assert data['next']['mode'] == 'stock' and data['live'] == {}
      body = {'field':'primary', 'value':'internal'}
      for headers in ({'Sec-Fetch-Site':'cross-site'}, {'Origin':'https://example.org'}):
        assert (await client.post(change, json=body, headers=headers)).status == 403
      assert (await client.post(change, data='test')).status == 403
      for bad in ([], {}, dict(body, other=True), dict(body, value='n16'), dict(body, field='controls'),
                  dict(body, field=[]), dict(body, value={}), {'field': 'probe', 'value': 'other'}):
        assert (await client.post(change, json=bad)).status == 400
      assert (await client.post(change, json={'field': 'probe', 'value': 'boot'})).status == 409
      assert app[api.PREPARATION].task is None
      response = await client.post(change, json=body)
      assert response.status == (202 if parked else 409)
      if parked:
        await app[api.PREPARATION].task
      result = await (await client.get(status)).json()
      assert result['next']['primary'] == ('internal' if parked else 'auto')
      assert result['boot'] is None
      if parked:
        assert result['job']['state'] == 'saved'
        api.models.freeze_boot()
        frozen = result['next']
        assert (await (await client.get(status)).json())['boot'] == frozen
        enable = {'field': 'mode', 'value': 'drive', 'expected': frozen, 'confirmDrive': True}
        assert (await client.post(change, json=enable)).status == 202
        await app[api.PREPARATION].task
        enabled = await (await client.get(status)).json()
        assert enabled['boot'] == frozen and enabled['next'] == dict(frozen, mode='drive')
        assert api.models.drive_selection() is None
        restore = {'field': 'mode', 'value': 'stock', 'expected': enabled['next']}
        assert (await client.post(change, json=restore)).status == 202
        await app[api.PREPARATION].task
        restored = await (await client.get(status)).json()
        assert restored['next'] == restored['boot'] == frozen

  asyncio.run(exercise())


def test_busy_repair_cannot_overlap_or_save_after_offroad_exit(tmp_path, monkeypatch):
  monkeypatch.setenv('CARROT_BIG_MODEL_DIR', str(tmp_path))
  parked, started, resume = Event(), Event(), Event()
  parked.set()
  params = SimpleNamespace(get_bool=lambda key: key == 'IsOffroad' and parked.is_set())
  monkeypatch.setattr(api, 'device_params', lambda: params)

  def download(field, key, offroad, progress, *, expected):
    assert expected == {**api.models.selection(), 'mode': 'stock'}
    assert (field, key) == ('large', 'n16')
    progress('downloading', key, 1, 2)
    started.set()
    assert resume.wait(5)
    if not offroad():
      raise ValueError('Interrupted')

  monkeypatch.setattr(api.models, 'choose', download)
  app = web.Application()
  api.register(app)

  async def exercise():
    async with TestClient(TestServer(app, host='127.0.0.1')) as client:
      change = '/api/driving-models/selection'
      status = '/api/driving-models/status'
      try:
        assert (await client.post(change, json={'field': 'large', 'value': 'n16'})).status == 202
        assert await asyncio.to_thread(started.wait, 3)
        data = await (await client.get(status)).json()
        assert data['job']['progress']['received'] == 1
        assert (await client.post(change, json={'field': 'probe', 'value': 'next'})).status == 409
        parked.clear()
      finally:
        resume.set()
      await app[api.PREPARATION].task
      result = await (await client.get(status)).json()
      assert not result['offroad'] and result['job'] == {'state': 'failed', 'model': 'n16', 'reason': 'offroad'}
      assert not api.models.prefs()

  asyncio.run(exercise())


def test_drive_confirmation_snapshot_and_rollback(tmp_path, monkeypatch):
  monkeypatch.setenv('CARROT_BIG_MODEL_DIR', str(tmp_path))
  offroad = Event()
  params = SimpleNamespace(get_bool=lambda key: key == 'IsOffroad' and offroad.is_set())
  monkeypatch.setattr(api, 'device_params', lambda: params)
  live = {'state': 'fallback', 'id': 'cd210', 'reason': 'USB'}
  monkeypatch.setattr(api.models, 'drive_status', lambda: live)
  calls = []
  monkeypatch.setattr(api.models, 'driving_enabled', lambda boot=False: not boot and bool(calls))

  def choose(field, key, parked, progress, *, expected):
    assert parked()
    calls.append((field, key, expected))

  monkeypatch.setattr(api.models, 'choose', choose)
  app = web.Application()
  api.register(app)

  async def exercise():
    async with TestClient(TestServer(app, host='127.0.0.1')) as client:
      change = '/api/driving-models/selection'
      status = '/api/driving-models/status'
      data = await (await client.get(status)).json()
      assert data['live'] == live
      previous = data['next']
      enable = {'field': 'mode', 'value': 'drive'}
      confirmed = dict(enable, expected=previous, confirmDrive=True)
      assert (await client.post(change, json=confirmed)).status == 409
      offroad.set()
      for invalid in (enable, dict(enable, expected=previous), dict(confirmed, confirmDrive=1), dict(confirmed, expected='stock')):
        assert (await client.post(change, json=invalid)).status == 400
      for stale in ({'mode': 'stock'}, dict(previous, primary='internal'), dict(previous, mode='drive')):
        assert (await client.post(change, json=dict(confirmed, expected=stale))).status == 409
      assert app[api.PREPARATION].task is None
      assert (await client.post(change, json=confirmed)).status == 202
      await app[api.PREPARATION].task
      assert calls == [('mode', 'drive', previous)]
      current = (await (await client.get(status)).json())['next']
      assert current == dict(previous, mode='drive')
      edit = {'field': 'primary', 'value': 'internal'}
      assert (await client.post(change, json=edit)).status == 400
      assert (await client.post(change, json=dict(edit, expected=current))).status == 400
      assert (await client.post(change, json=dict(edit, expected=previous, confirmDrive=True))).status == 409
      assert (await client.post(change, json=dict(edit, expected=current, confirmDrive=True))).status == 202
      await app[api.PREPARATION].task
      assert calls[-1] == ('primary', 'internal', current)
      restore = {'field': 'mode', 'value': 'stock', 'expected': current}
      assert (await client.post(change, json=restore)).status == 202
      await app[api.PREPARATION].task
      assert calls[-1] == ('mode', 'stock', current)

      def missing(*_args):
        raise FileNotFoundError

      monkeypatch.setattr(api.models, 'catalog', missing)
      monkeypatch.setattr(api.models, 'selection', missing)
      assert (await (await client.get('/api/driving-models/catalog')).json())['models'] == []
      unavailable = (await (await client.get(status)).json())['next']
      assert unavailable == {'mode': 'drive'}
      assert (await client.post(change, json=dict(edit, expected=unavailable, confirmDrive=True))).status == 409
      assert (await client.post(change, json=dict(restore, expected=unavailable))).status == 202
      await app[api.PREPARATION].task
      assert calls[-1] == ('mode', 'stock', None)

  asyncio.run(exercise())


@pytest.mark.parametrize('condition', ['park', 'drive', 'moving', 'stale', 'invalid', 'can_error', 'engaged', 'future'])
def test_park_preview_checks_fresh_valid_stationary_park(monkeypatch, condition):
  now = 5_000_000_000
  monkeypatch.setattr(api.time, 'monotonic_ns', lambda: now)
  car = SimpleNamespace(gearShifter='drive' if condition == 'drive' else 'park',
                        canValid=condition != 'can_error', standstill=condition != 'moving',
                        vEgo=0.2 if condition == 'moving' else 0.)
  timestamp = now - 600_000_000 if condition == 'stale' else now + 1 if condition == 'future' else now - 50_000_000

  class Feed:
    logMonoTime = {'carState': timestamp}
    valid = {'carState': condition != 'invalid'}

    def update(self, timeout):
      assert timeout == 0

    def __getitem__(self, key):
      assert key == 'carState'
      return car

  preview = api.ParkPreview()
  preview.sm = Feed()
  params = SimpleNamespace(get_bool=lambda key: key == 'IsEngaged' and condition == 'engaged')
  assert preview.read(params) is (condition == 'park')


def test_park_preview_does_not_authorize_writes_with_ignition_on(tmp_path, monkeypatch):
  monkeypatch.setenv('CARROT_BIG_MODEL_DIR', str(tmp_path))
  flags = {'IsOnroad'}
  monkeypatch.setattr(api, 'device_params', lambda: SimpleNamespace(get_bool=flags.__contains__))
  app = web.Application()
  api.register(app)
  monkeypatch.setattr(app[api.PREPARATION].park_preview, 'read', lambda params: True)

  async def exercise():
    async with TestClient(TestServer(app, host='127.0.0.1')) as client:
      path = '/api/driving-models/'
      current = await (await client.get(path + 'status')).json()
      assert current['parkPreview'] is True and current['offroad'] is False
      for body in ({'field': 'primary', 'value': 'internal'},
                   {'field': 'mode', 'value': 'drive', 'expected': current['next'], 'confirmDrive': True},
                   {'field': 'probe', 'value': 'next'}):
        reply = await client.post(path + 'selection', json=body)
        assert reply.status == 409
      assert app[api.PREPARATION].task is None and not api.models.prefs()

  asyncio.run(exercise())


@pytest.mark.parametrize('scenario', ['success', 'springbok', 'lat2v3', 'exit_park', 'conflicting_save', 'unprepared', 'no_boot'])
def test_park_next_boot_http(tmp_path, monkeypatch, scenario):
  models = api.models
  monkeypatch.setenv('CARROT_BIG_MODEL_DIR', str(tmp_path))
  boot_id = ['boot-a']
  monkeypatch.setattr(models.library, 'boot_id', lambda: boot_id[0])
  park = Event()
  park.set()
  started, resume = Event(), Event()
  if scenario != 'no_boot':
    models.freeze_boot()
  boot = models.prefs(True)
  flags = {'IsOnroad'}
  monkeypatch.setattr(api, 'device_params', lambda: SimpleNamespace(get_bool=flags.__contains__))
  app = web.Application()
  api.register(app)
  service = app[api.PREPARATION]
  monkeypatch.setattr(service.park_preview, 'read', lambda params: park.is_set())
  verify = models.verify_park_profile

  def validate(selection):
    started.set()
    assert resume.wait(5)
    verify(selection)

  def no_write_path(*args, **kwargs):
    pytest.fail('Park must never invoke the installation or live-switch path')

  monkeypatch.setattr(models, 'verify_park_profile', validate)
  monkeypatch.setattr(models, 'choose', no_write_path)
  monkeypatch.setattr(models, 'prepare_catalog_model', no_write_path)

  async def exercise():
    async with TestClient(TestServer(app, host='127.0.0.1')) as client:
      path = '/api/driving-models/'
      current = await (await client.get(path + 'status')).json()
      assert current['parkSave'] is (scenario != 'no_boot')
      selection = dict(small=models.op10.SCARAB if scenario == 'unprepared' else 'cd210',
                       large=models.op10.SPRINGBOK if scenario == 'springbok' else models.JETLINK_CINQUE_V3, primary='jetlink')
      if scenario == 'lat2v3':
        selection['large'] = 'jetlink-eaa9ced0ec733f4cb79b105ff5ac8c02f6fa87d86c5ad69734c36dbc94c76f2c'
      body = {'selection': selection, 'expected': current['next'], 'confirmDrive': True}
      endpoint = path + 'park-selection'
      assert (await client.post(endpoint, json=body, headers={'Origin':'https://example.org'})).status == 403
      assert (await client.post(endpoint, json=dict(body, confirmDrive=False))).status == 400
      assert (await client.post(endpoint, json=dict(body, expected={}))).status == 409
      assert (await client.post(endpoint, json=dict(body, selection=dict(selection, large='n16')))).status == 400
      park.clear()
      assert (await client.post(endpoint, json=body)).status == 409
      park.set()
      assert (await client.post(path + 'selection', json={'field':'probe', 'value':'next'})).status == 409
      reply = await client.post(endpoint, json=body)
      if scenario == 'no_boot':
        assert reply.status == 409 and service.task is None and not models.prefs()
        return
      assert reply.status == 202
      try:
        assert await asyncio.to_thread(started.wait, 3)
        assert (await client.post(endpoint, json=body)).status == 409
        if scenario == 'exit_park':
          park.clear()
        if scenario == 'conflicting_save':
          models.library.atomic_json(models.directory() / 'selection.json', {'primary': 'internal'})
      finally:
        resume.set()
      await service.task
      assert models.prefs(True) == boot
      assert models.drive_selection() is None
      after = await (await client.get(path + 'status')).json()
      if scenario in ('success', 'springbok', 'lat2v3'):
        assert after['job'] == {'state': 'saved', 'model': 'drive', 'parkSave': True}
        assert after['next'] == dict(selection, mode='drive')
        models.freeze_boot()  # Restart of a process, same physical boot.
        assert models.drive_selection() is None
        boot_id[0] = 'boot-b'
        models.freeze_boot()
        assert models.drive_selection() == selection
      else:
        assert after['job']['state'] == 'failed'
        assert after['job']['reason'] == {'exit_park':'park_changed', 'conflicting_save':'ValueError',
                                          'unprepared':'ModelNotPrepared'}[scenario]
        assert models.prefs() == ({'primary':'internal'} if scenario == 'conflicting_save' else {})

  asyncio.run(exercise())


def test_park_can_stage_original_mode_without_preparation(tmp_path, monkeypatch):
  models = api.models
  monkeypatch.setenv('CARROT_BIG_MODEL_DIR', str(tmp_path))
  boot_id = ['boot-a']
  monkeypatch.setattr(models.library, 'boot_id', lambda: boot_id[0])
  saved = dict(mode='drive', small='cd210', big=models.JETLINK_CINQUE_V3, primary='jetlink')
  models.library.atomic_json(models.directory() / 'selection.json', saved)
  models.freeze_boot()
  frozen = models.prefs(True)
  drive = models.drive_selection()
  assert drive is not None
  flags = {'IsOnroad'}
  monkeypatch.setattr(api, 'device_params', lambda: SimpleNamespace(get_bool=flags.__contains__))
  app = web.Application()
  api.register(app)
  service = app[api.PREPARATION]
  park_read = lambda _: False
  monkeypatch.setattr(service.park_preview, 'read', lambda params: park_read(params))

  def prohibited(*args, **kwargs):
    pytest.fail('Restoring Carrot in Park must not validate, download, or switch models')

  monkeypatch.setattr(models, 'verify_park_profile', prohibited)
  monkeypatch.setattr(models, 'choose', prohibited)

  async def exercise():
    nonlocal park_read
    async with TestClient(TestServer(app, host='127.0.0.1')) as client:
      base = '/api/driving-models/'
      endpoint = base + 'park-selection'
      current = await (await client.get(base + 'status')).json()
      body = {'mode': 'stock', 'expected': current['next'], 'confirmDrive': True}
      assert (await client.post(endpoint, json=body)).status == 409
      park_read = lambda _: True
      assert (await client.post(endpoint, json=dict(body, mode='invalid'))).status == 400
      assert (await client.post(endpoint, json=dict(body, selection=drive))).status == 400
      assert (await client.post(endpoint, json=dict(body, expected={}))).status == 409
      gate = iter([True, False, False])
      park_read = lambda _: next(gate, False)
      assert (await client.post(endpoint, json=body)).status == 202
      await service.task
      assert service.job['reason'] == 'park_changed'
      assert models.prefs() == saved
      park_read = lambda _: True
      assert (await client.post(endpoint, json=body)).status == 202
      await service.task
      actual = await (await client.get(base + 'status')).json()
      assert actual['job'] == {'state': 'saved', 'model': 'stock', 'parkSave': True}
      assert models.prefs() == dict(saved, mode='stock')
      assert models.prefs(True) == frozen
      assert models.drive_selection() == drive
      models.freeze_boot()
      assert models.drive_selection() == drive
      boot_id[0] = 'boot-b'
      models.freeze_boot()
      assert models.drive_selection() is None

  asyncio.run(exercise())
