"""Offroad-only configuration of next-boot driving models and optional synthetic tests."""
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

  async def prepare(self, params, field, key, expected):
    def parked():
      return not self.closing.is_set() and models.parked(params)
    try:
      if field == 'probe':
        from openpilot.selfdrive.modeld.model_observer import probe
        result = await asyncio.to_thread(probe, key, parked, self.progress)
        self.job = {'state': 'observed', 'model': key, 'result': result}
      else:
        await asyncio.to_thread(models.choose, field, key, parked, self.progress, expected=expected)
        self.job = {'state': 'saved', 'model': key}
    except Exception as exc:
      self.job = {'state': 'failed', 'model': key, 'reason': type(exc).__name__ if parked() else 'offroad'}


PREPARATION = web.AppKey('driving_model_preparation', Preparation)
CATALOG_ERRORS = (OSError, ValueError, KeyError, TypeError, AttributeError)


def profile(boot=False):
  mode = 'drive' if models.driving_enabled(boot) else 'stock'
  try:
    return {**models.selection(boot), 'mode': mode}
  except CATALOG_ERRORS:
    # A missing optional catalog must not prevent reverting to Carrot.
    return {'mode': mode}


async def catalog(_request):
  try:
    entries = models.catalog()
    items = models.model_items()
  except CATALOG_ERRORS:
    return web.json_response({'models': []}, headers={'Cache-Control': 'no-store'})
  rows = []
  for big, key, name in items:
    entry = entries.get(key, {})
    rows.append({'id': key, 'name': name, 'size': 'large' if big else 'small',
                 'source': 'comma.ai' if key in models.op10.MODELS else 'sunnypilot' if key in entries else 'carrot-wip',
                 'sha256': entry.get('sha256'), 'alias': entry.get('source_key') or entry.get('weight_key')})
  return web.json_response({'models': rows}, headers={'Cache-Control': 'no-store'})


async def status(request):
  params = device_params()
  data = {'offroad': models.parked(params), 'observationOnly': False, 'live': models.drive_status(),
          'boot': profile(True) if models.prefs(True) else None, 'next': profile(),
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
  if not isinstance(data, dict) or data.keys() - {'field', 'value', 'expected', 'confirmDrive'}:
    raise web.HTTPBadRequest()
  field, value = data.get('field'), data.get('value')
  if not isinstance(field, str) or not isinstance(value, str):
    raise web.HTTPBadRequest()
  expected = None
  if field == 'probe':
    if value not in ('boot', 'next') or len(data) != 2:
      raise web.HTTPBadRequest()
  else:
    try:
      if not models.available(field, value):
        raise web.HTTPBadRequest()
    except CATALOG_ERRORS:
      raise web.HTTPConflict() from None
    current = profile()
    reverting = field == 'mode' and value == 'stock'
    complete = current.keys() == {'small', 'large', 'primary', 'mode'}
    if not complete and not reverting:
      raise web.HTTPConflict()
    if field == 'mode' or current['mode'] == 'drive':
      if not isinstance(data.get('expected'), dict) or (not reverting and data.get('confirmDrive') is not True):
        raise web.HTTPBadRequest()
    if data.get('expected', current) != current:
      raise web.HTTPConflict()
    # Bind even a legacy stock-only edit to the profile checked here. The native
    # selector may change it before choose() acquires the shared lock.
    expected = current if complete else None
  job = request.app[PREPARATION]
  params = device_params()
  if (job.closing.is_set() or not models.parked(params) or (job.task is not None and not job.task.done())
      or (field == 'probe' and value == 'boot' and not models.prefs(True))):
    return web.json_response({'ok': False}, status=409)
  job.job = {'state': 'preparing', 'model': value}
  job.task = asyncio.create_task(job.prepare(params, field, value, expected))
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
