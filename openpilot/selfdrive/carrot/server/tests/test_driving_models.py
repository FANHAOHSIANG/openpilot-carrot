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
      assert len(rows) == 119 and all(row['id'] != 'md-v3' for row in rows)
      status = '/api/driving-models/status'
      change = '/api/driving-models/selection'
      data = await (await client.get(status)).json()
      assert data['offroad'] is parked and data['observationOnly'] and data['boot'] is None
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
        assert (await (await client.get(status)).json())['boot'] == result['next']

  asyncio.run(exercise())


def test_busy_repair_cannot_overlap_or_save_after_offroad_exit(tmp_path, monkeypatch):
  monkeypatch.setenv('CARROT_BIG_MODEL_DIR', str(tmp_path))
  parked, started, resume = Event(), Event(), Event()
  parked.set()
  params = SimpleNamespace(get_bool=lambda key: key == 'IsOffroad' and parked.is_set())
  monkeypatch.setattr(api, 'device_params', lambda: params)

  def download(field, key, offroad, progress):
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
