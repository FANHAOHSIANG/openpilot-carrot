"""Offroad-only access to the independent model observer."""
import asyncio
from threading import Event

from aiohttp import web

from openpilot.common import sunny_models as models
from .services.params import HAS_PARAMS, Params


def device_params():
  return Params() if HAS_PARAMS and Params is not None else None


class Preparation:
  def __init__(self):
    self.task = None
    self.job = {}
    self.closing = Event()

  def progress(self, phase, name, received, total):
    self.job = {**self.job, 'progress': {'phase': phase, 'file': name, 'received': received, 'total': total}}

  async def prepare(self, params, field, key):
    def parked():
      return not self.closing.is_set() and models.parked(params)
    try:
      if field == 'probe':
        from openpilot.selfdrive.modeld.model_observer import probe
        result = await asyncio.to_thread(probe, key, parked, self.progress)
        self.job = {'state': 'observed', 'model': key, 'result': result}
      else:
        await asyncio.to_thread(models.choose, field, key, parked, self.progress)
        self.job = {'state': 'saved', 'model': key}
    except Exception as exc:
      self.job = {'state': 'failed', 'model': key, 'reason': type(exc).__name__ if parked() else 'offroad'}


PREPARATION = web.AppKey('driving_model_preparation', Preparation)


async def catalog(_request):
  entries = models.catalog()
  rows = []
  for big, key, name in models.model_items():
    entry = entries.get(key, {})
    rows.append({'id': key, 'name': name, 'size': 'large' if big else 'small',
                 'source': 'comma.ai' if key in models.op10.MODELS else 'sunnypilot' if key in entries else 'carrot-wip',
                 'sha256': entry.get('sha256'), 'alias': entry.get('source_key') or entry.get('weight_key')})
  return web.json_response({'models': rows}, headers={'Cache-Control': 'no-store'})


async def status(request):
  params = device_params()
  data = {'offroad': models.parked(params), 'observationOnly': True,
          'boot': models.selection(True) if models.prefs(True) else None, 'next': models.selection(),
          'job': request.app[PREPARATION].job}
  return web.json_response(data, headers={'Cache-Control': 'no-store'})


async def change(request):
  if (request.content_type != 'application/json' or request.headers.get('Sec-Fetch-Site', 'same-origin') != 'same-origin'
      or request.headers.get('Origin', str(request.url.origin())) != str(request.url.origin())):
    raise web.HTTPForbidden()
  try:
    data = await request.json()
  except (ValueError, UnicodeError):
    raise web.HTTPBadRequest() from None
  if not isinstance(data, dict) or set(data) != {'field', 'value'}:
    raise web.HTTPBadRequest()
  field, value = data['field'], data['value']
  if not isinstance(field, str) or not isinstance(value, str):
    raise web.HTTPBadRequest()
  if not (models.available(field, value) or (field == 'probe' and value in ('boot', 'next'))):
    raise web.HTTPBadRequest()
  job = request.app[PREPARATION]
  params = device_params()
  if (job.closing.is_set() or not models.parked(params) or (job.task is not None and not job.task.done())
      or (field == 'probe' and value == 'boot' and not models.prefs(True))):
    return web.json_response({'ok': False}, status=409)
  job.job = {'state': 'preparing', 'model': value}
  job.task = asyncio.create_task(job.prepare(params, field, value))
  return web.json_response({'ok': True, 'job': job.job}, status=202)


def register(app):
  app[PREPARATION] = Preparation()

  async def lifecycle(app):
    yield
    job = app[PREPARATION]
    job.closing.set()
    if job.task is not None:
      await job.task

  app.cleanup_ctx.append(lifecycle)
  app.router.add_get('/api/driving-models/catalog', catalog)
  app.router.add_get('/api/driving-models/status', status)
  app.router.add_post('/api/driving-models/selection', change)
