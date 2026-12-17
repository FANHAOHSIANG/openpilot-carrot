"""Next-boot model settings, with offroad-only downloads and synthetic tests."""
import asyncio
import math
import time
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
    self.park_preview = ParkPreview()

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

  async def save_park(self, params, chosen, expected, mode):
    def allowed():
      return not self.closing.is_set() and self.park_preview.read(params)
    try:
      if mode == 'drive':
        await asyncio.to_thread(models.verify_park_profile, chosen)
      models.save_park_profile(chosen, expected, allowed, mode=mode)
      self.job = {'state': 'saved', 'model': mode, 'parkSave': True}
    except Exception as exc:
      self.job = {'state': 'failed', 'model': mode, 'parkSave': True,
                  'reason': type(exc).__name__ if allowed() else 'park_changed'}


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
  registry = models.jetlink_models()
  for big, key, name in items:
    entry = entries.get(key, {})
    jetlink = models.jetlink_spec({'primary': 'jetlink', 'large': key}) if big else None
    if key in registry and registry[key].get('preview'):
      name += ' · Preview'
    rows.append({'id': key, 'name': name, 'size': 'large' if big else 'small',
                 'source': 'JetLink' if models.jetlink_only(key) else
                 'comma.ai' if key in models.op10.MODELS else 'sunnypilot' if key in entries else 'carrot-wip',
                 'sha256': entry.get('sha256') or (jetlink or {}).get('sha256'),
                 'alias': entry.get('source_key') or entry.get('weight_key'),
                 'jetlink': jetlink is not None, 'jetlinkOnly': models.jetlink_only(key)})
  unavailable = [{'name': row['name'], 'reason': row['status']} for row in models.jetlink_registry()
                 if row['status'] != 'reviewed']
  return web.json_response({'models': rows, 'jetlinkUnavailable': unavailable}, headers={'Cache-Control': 'no-store'})



class ParkPreview:
  """Fail-closed P indication for drafts and next-boot saves."""
  def __init__(self):
    self.sm = None
    self.retry_at = 0.

  def read(self, params):
    try:
      if params is None or params.get_bool('IsEngaged'):
        return False
      if self.sm is None:
        if time.monotonic() < self.retry_at:
          return False
        from openpilot.cereal import messaging
        self.sm = messaging.SubMaster(['carState'])
      self.sm.update(0)
      sample = self.sm['carState']
      age = time.monotonic_ns() - self.sm.logMonoTime['carState']
      return bool(0 <= age < 500_000_000 and self.sm.valid['carState'] and sample.canValid
                  and str(sample.gearShifter) == 'park' and sample.standstill
                  and math.isfinite(sample.vEgo) and abs(sample.vEgo) < 0.1)
    except Exception:
      self.sm = None
      self.retry_at = time.monotonic() + 5.
      return False


async def status(request):
  params = device_params()
  offroad = models.parked(params)
  park = not offroad and request.app[PREPARATION].park_preview.read(params)
  frozen = bool(models.prefs(True))
  data = {'offroad': offroad, 'parkPreview': park, 'parkSave': park and frozen,
          'observationOnly': False, 'live': models.drive_status(),
          'boot': profile(True) if frozen else None, 'next': profile(),
          'job': request.app[PREPARATION].job}
  return web.json_response(data, headers={'Cache-Control': 'no-store'})


def same_origin(request):
  origin = str(request.url.origin())
  return (request.content_type == 'application/json' and request.headers.get('Sec-Fetch-Site', 'same-origin') == 'same-origin'
          and request.headers.get('Origin', origin) == origin)


async def park_selection(request):
  if not same_origin(request):
    raise web.HTTPForbidden()
  try:
    body = await request.json()
    if not isinstance(body, dict) or body.get('confirmDrive') is not True:
      raise web.HTTPBadRequest()
    if body.keys() == {'mode', 'expected', 'confirmDrive'} and body['mode'] == 'stock':
      mode, chosen = 'stock', None
    elif body.keys() == {'selection', 'expected', 'confirmDrive'} and models.valid_park_profile(body['selection']):
      mode, chosen = 'drive', body['selection']
    else:
      raise web.HTTPBadRequest()
    current = profile()
    if current.keys() != {'small', 'large', 'primary', 'mode'} or body['expected'] != current:
      raise web.HTTPConflict()
  except (ValueError, UnicodeError):
    raise web.HTTPBadRequest() from None
  except CATALOG_ERRORS:
    raise web.HTTPConflict() from None
  job, params = request.app[PREPARATION], device_params()
  if (job.closing.is_set() or (job.task is not None and not job.task.done()) or not models.prefs(True)
      or not job.park_preview.read(params)):
    raise web.HTTPConflict()
  job.job = {'state': 'preparing', 'model': mode, 'parkSave': True}
  job.task = asyncio.create_task(job.save_park(params, chosen, current, mode))
  return web.json_response({'ok': True, 'job': job.job}, status=202)



async def change(request):
  if not same_origin(request):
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
  app.router.add_post('/api/driving-models/park-selection', park_selection)
