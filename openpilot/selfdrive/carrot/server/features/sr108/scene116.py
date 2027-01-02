"""Paired, display-only SR observations. No JPEG, control input or publisher."""
import json
import math
import time


def instruments(sm, now):
  def current(key, age=.5):
    if sm.valid.get(key) and 0 <= now-sm.logMonoTime[key]*1e-9 < age:
      return sm[key]
    return None

  data = {}
  # Only a real, current lateral-control decision may light up a mode.
  car = current('carState')
  # A display-only deadline from the actual event, never the cached meter read.
  # Compact HUD frames carry neither CAN validity field. Do not infer them from speed.
  if (car is not None and getattr(car, 'canValid', None) is True and
      getattr(car, 'canTimeout', None) is False and getattr(car, 'gearShifter', None) == 'drive'):
    data['_signalDriveUntil143'] = float(sm.logMonoTime['carState']) * 1e-9 + .5
  cc, controls = current('carControl', .35), current('controlsState', .35)
  if car and car.canValid and not car.canTimeout and cc is not None and controls is not None:
    source = str(getattr(controls, 'steeringTargetSource', 'unknown'))
    if not getattr(cc, 'latActive', False) or source == 'off':
      data['steer'] = 'off'
    elif source in ('model', 'lane', 'parallax', 'centering'):
      data['steer'] = source
  # The offline observer pauses for external navigation. Report the actual
  # winner independently, without copying free-form diagnostic strings.
  man = current('carrotMan', .35)
  if man and getattr(man, 'preDiag', None) is not None:
    try:
      from openpilot.selfdrive.carrot.pre_diagnostics import read_diag
      diag = read_diag(man)
      if diag:
        data['preDiag'] = diag
        # Account for the HUD scene cache as well as time in transit.
        data['_diagUntil'] = sm.logMonoTime['carrotMan']*1e-9 + .35
    except Exception:
      pass  # Old or malformed diagnostics cannot hide valid meters.
  if man and man.desiredSource:
    source = str(man.desiredSource)
    data['selected'] = source if source in ('pre', 'road', 'route', 'vturn', 'atc', 'atc2', 'turn', 'cam', 'bump') else 'other'
  if data.get('selected') == 'pre':
    from openpilot.selfdrive.carrot.pre_display import read_pre
    frame = read_pre(man)
    if frame is not None:
      data['preHud'] = frame._asdict()
  if car and car.canValid and not car.canTimeout:
    if 0 < car.vCruise < 255:
      data['set'] = round(car.vCruise)
    sd = current('selfdriveState')
    if sd is not None:
      level = getattr(sd.personality, 'raw', None)
      if level in (0, 1, 2, 3):
        data['gap'] = level+1
    cc = current('carControl')
    data['active'] = bool(car.cruiseState.enabled or (cc and cc.longActive))
  # Match Tony's source selection. Never promote the initial carrotMan 30,
  # a camera alert or the set speed to a road sign.
  selected = current('navInstructionCarrot', 2.)
  native = current('navInstruction', 2.)
  navi = current('carrotNavi', 2.)
  source = getattr(selected, 'carrotSourceMonoTime', 0)
  kind = str(selected.carrotSource) if source and 0 <= now-source*1e-9 < 2 else ''
  if kind == 'native':
    native = selected
  if kind == 'external' or native is None:
    if navi and navi.schemaVersion == 1 and navi.connected and navi.sessionId:
      speed = navi.speed
      stamp = speed.meta.receivedMonoTimeNanos
      if (speed.meta.present and speed.roadLimitValid and 10 <= speed.roadLimitKph <= 200 and
          stamp and 0 <= now-stamp*1e-9 < 2):
        data['limit'] = speed.roadLimitKph
  if kind != 'external' and native and 9.99 <= native.speedLimit*3.6 <= 200.01:
    data['limit'] = round(native.speedLimit*3.6)
  return data


def _front(data, now):
  from openpilot.selfdrive.ui.onroad.scene_occupancy import read_surface
  surface = read_surface(now)
  seen = surface.display(now)
  # Don't display an uncompensated surface after moving more than four metres.
  deadline = surface.expires
  if surface.motion:
    speed, yaw = surface.motion
    if speed:
      deadline = min(deadline, surface.stamp+4/speed)
    if yaw:
      deadline = min(deadline, surface.stamp+.2/abs(yaw))
  else:
    deadline = min(deadline, surface.stamp+.15)
  if seen.frame >= 0 and deadline > now:
    def xy(points):
      return [[round(d, 2), round(y, 2)] for d, y, _ in points if math.isfinite(d+y) and 2 <= d <= 46 and abs(y) <= 18]
    data.update(spaceMs=int(1000*(deadline-now)), cells=xy(seen.cells), ground=xy(seen.ground))


def _wide(data, now):
  from .wide116 import add_wide
  add_wide(data, now)


def _pending_road(now):
  # A slow second pass should not cost the first one. Never synthesize a
  # second lens or transfer lights, tracks or space data between exposures.
  from openpilot.selfdrive.ui.onroad import scene_objects as scene
  if __package__ == 'sr108':
    from cockpit_vision import ROAD_READY
  else:
    from ..cockpit_vision import ROAD_READY
  try:
    with ROAD_READY.open() as f:
      packet = json.loads(f.read(8192))
    boot = scene.camera_clock()
    age = max(now-packet['eof']*1e-9, boot-packet['bootEof']*1e-9)
    if scene.fresh_packet(packet, now, boot):
      ttl = int((.65-age)*1000)
      if ttl > 0:
        return dict(objects=scene.positioned_objects(packet), ttl=ttl, lenses=['road'],
                    lamps=[], lampMs=0, pendingWide=True)
  except (OSError, ValueError, TypeError, KeyError, IndexError, ArithmeticError):
    pass
  return None


def observations(now, space, *, detailed=False):
  from openpilot.selfdrive.ui.onroad.scene_objects import cockpit_classifications
  warnings = {}
  detail = {}
  opts = {'sr_detail': detail} if detailed else {}
  rows, ttl, heads, lamps, lenses = cockpit_classifications(now, with_lenses=True, warnings=warnings, **opts)
  if (detail.get('remaining',0)>0 and ttl>0 and 'road' in lenses and not warnings.get('night116')
      and warnings.get('lampTrack')!='conflict'):
    # Only a verified in-housing red + arrow can disambiguate the legacy
    # mixed-light guard for this SR viewer. Other displays keep their guard.
    head = detail['head']
    bulbs = head.get('bulbs')
    red_arrow = (isinstance(bulbs,list) and ['red','disc',True] in bulbs and any(
      ['green',d,True] in bulbs for d in ('left','straight','right')))
    if head.get('v')==2 and head.get('verified') is True and (not warnings.get('mixedMs') or red_arrow):
      warnings.pop('mixedMs',None)
      warnings['signalHead131'] = head
      heads, lamps = [], min(ttl,detail['remaining'])
  # A colour sample alone cannot distinguish a circular green from a turn
  # arrow. Do not show a solid green on this viewer as detail expires.
  if detailed and 'signalHead131' not in warnings and any(len(row)>4 and row[4]=='green' for row in heads):
    heads, lamps = [], 0
  data = dict(objects=rows, ttl=ttl, lamps=heads, lampMs=lamps, lenses=lenses, **warnings)
  # SR125 counts transport time against remaining validity. Where the
  # previous pair has less than 35 ms left, prefer a newer exposure only
  # if it is outside the 80 ms pairing window. Never displace a live signal.
  if (ttl < 35 or not lenses) and not heads and not warnings:
    pending = _pending_road(now)
    if pending and (not ttl or not lenses or pending['ttl'] > ttl + 80):
      data = pending
  json.dumps(data, allow_nan=False)
  if space:
    # An unavailable optional surface must not erase either lens's detections.
    for attach in (_wide, _front):
      extra = {}
      try:
        attach(extra, now)
        if extra:
          json.dumps(extra, allow_nan=False)
          data.update(extra)
      except (ImportError, OSError, ValueError, TypeError, AttributeError, KeyError, IndexError, ArithmeticError, RuntimeError):
        continue
  return data


def snapshot(app, req, broker=None, owner=None):
  result = {}
  signal_until = None
  reader = app.get('sr_instruments')
  if reader:
    try:
      meters = reader()
      if isinstance(meters, dict):
        if '_signalDriveUntil143' in meters or '_diagUntil' in meters:
          meters = meters.copy()
          signal_until = meters.pop('_signalDriveUntil143', None)
        if '_diagUntil' in meters:
          remaining = min(350, int((meters.pop('_diagUntil')-time.monotonic())*1000))
          meters['selectedMs'] = max(0, remaining)
          if remaining > 0:
            meters['preDiagMs'] = remaining
          else:
            for field in ('preDiag', 'selected', 'preHud'):
              meters.pop(field, None)
        json.dumps(meters, allow_nan=False)
        result['meters'] = meters
    except Exception:
      # Neither a cached decision nor a malformed instrument reply grants permission.
      signal_until = None
  prefer_mac = req.get('visionMode') in ('mac', 'auto')
  scene = req.get('scene') is True and req.get('visionMode') not in ('android', 'off')
  if broker and not (prefer_mac and scene):
    broker.release(owner)
  if not scene:
    return result
  params, viewer = app.get('params'), app.get('cockpit_vision')
  # The standalone route observer has no camera worker or vehicle bindings.
  # Preserve the instruments and skip loading the rest of the web server.
  if viewer is None:
    return dict(result, status='disabled')
  if __package__ == 'sr108':
    from cockpit_vision import allowed
  else:
    from ..cockpit_vision import allowed
  if not allowed(params):
    if broker:
      broker.release(owner)
    reason = 'offroad' if params is not None and params.get_bool('CarrotVisionEnabled') else 'permission'
    return dict(result, status='disabled', reason=reason)
  space = req.get('space') is True
  objects = None
  if prefer_mac and broker:
    state, objects = broker.view(owner, req['visionMode'])
    result.update(visionSource='mac' if objects else 'c4', macState=state)
  # Only the paired SR signal fallback needs proof of a current D sample.
  # Recheck it on every request, including the one following a successful probe.
  probe = req.get('macProbe130') is True
  if (prefer_mac and not objects and req.get('signalDrive143') is True
      and req.get('lampDetail131') is True):
    remaining = signal_until - time.monotonic() if type(signal_until) is float else 0.
    ms = int(remaining * 1000) if 0 < remaining <= .5 else 0
    result['signalDriveMs143'] = ms
    if not ms or result.get('macState') not in ('waiting', 'idle', 'off', 'stale', 'unavailable', 'warming'):
      probe = True
    space = False
  if prefer_mac and probe:
    # Maintain the paired Mac lease above. Android handles local recognition
    # while Mac is unavailable, so do not renew this viewer's C4 workload.
    if not objects:
      if result.get('macState') == 'busy' and getattr(broker, 'hold130', ''):
        result['macHold130'] = broker.hold130
      return dict(result, status='ok', visionSource=None, macState=result.get('macState', 'unavailable'))
    # Empty detections are still a live Mac sample. Only the requested
    # auxiliary space/lamps pass below needs the cockpit worker.
    if not space:
      return dict(result, status='ok', **objects)
  if objects:
    viewer.watch(params, space=space, auxiliary=True)
  else:
    viewer.watch(params, space=space)
  try:
    health = viewer.diagnostics()
    if isinstance(health, dict):
      result['visionHealth'] = health
  except (AttributeError, OSError, ValueError, TypeError, RuntimeError):
    pass
  try:
    detailed = req.get('lampDetail131') is True and hasattr(viewer,'request_heads')
    if detailed:
      viewer.request_heads(params)
    data = observations(time.monotonic(), space, detailed=True) if detailed else observations(time.monotonic(), space)
    if objects:
      # A local object's index must not identify a different Mac detection.
      for key in ('pendingWide', 'bikes', 'bikeMs'):
        data.pop(key, None)
      data.update(objects)
    return dict(result, status='ok', **data)
  except (ImportError, OSError, ValueError, TypeError, AttributeError, KeyError, ArithmeticError):
    if objects:
      return dict(result, status='ok', lamps=[], lampMs=0, **objects)
    return dict(result, status='unavailable')
