"""Local planning for Bridge SR. Paired SR checks, no cereal publisher or persistent destinations."""
from __future__ import annotations

import asyncio
import contextlib
import ipaddress
import math
import os
from pathlib import Path

from aiohttp import web

from .data import NavigationData
from .offline_route import OfflineRouter, STYLES, turn_text
from .places import Places
from .guidance import Feed, Plan
from . import secure, mac116
from .ev_energy import EnergyReader
from .obd139 import ObdReader
from .dtc139 import FaultReader
from openpilot.selfdrive.carrot import sr_pair
import json
from .automatic import AutoCheck
from .traffic import Traffic, OnRoute, apply_choices
from .parking143 import Parking143

ROOT = Path(os.environ.get('CARROT_SR108_DIR', '/data/media/0/carrot/sr108'))
PROTOCOL = 'carrot-sr108'


def valid_xy(p):
  return (isinstance(p, list) and len(p) == 2 and all(type(x) in (float, int) and math.isfinite(x) for x in p)
          and 118 <= p[0] <= 123 and 21 <= p[1] <= 27)


def search(root, query, near):
  with contextlib.closing(Places(root / 'taiwan.places')) as db:
    return db.search(query, tuple(reversed(near)) if near else None, limit=16)


def _display_shape143(steps, path):
  # trace_attributes joins the first line and each following line[1:].
  # directions also de-duplicates coordinates. Verify every retained index
  # against the actual source geometry; an interior duplicate shifts all
  # subsequent attributes. Never repair it by cutting a row off the end.
  cursor = 0
  for i, step in enumerate(steps):
    line = step['geometry']['coordinates']
    if not line or (i and line[0] != path[cursor-1]):
      return 'shape'
    if (i and i == len(steps)-1 and step['maneuver'].get('type') == 'arrive'
        and cursor == len(path) and line == [path[-1], path[-1]]):
      return 'arrival'
    for point in (line[1:] if i else line):
      if cursor >= len(path) or point != path[cursor]:
        return 'shape'
      cursor += 1
  return 'aligned' if cursor == len(path) else 'shape'


def _display_route143(response):
  # This is a separate response dict, after Plan takes ownership. Do not
  # mutate the route, PRE metadata or progress indices used by the vehicle.
  shape = response.pop('_display_shape143', None)
  if shape == 'shape':
    response.update(profile=[], profileState143='profile_shape')
  elif shape == 'arrival':
    profile = response.get('profile')
    if (isinstance(profile, list) and len(profile) >= 2
        and profile[-1] == [len(response['path'])-1, None, '', '']
        and type(profile[-1][0]) is int):
      # This start index has no outgoing segment, even on the original
      # geometry. No real, unknown or conflicting segment is rewritten.
      response['profile'] = profile[:-1]


def directions(router, points, bearing, style):
  raw = router.route(points, bearing, 'zh', style, stops=True)
  if not raw:
    raise ValueError('route unavailable')
  route = raw['routes'][0]
  path, steps = [], []
  for step in route['legs'][0]['steps']:
    line = step['geometry']['coordinates']
    if not line:
      continue
    if not path or path[-1] != line[0]:
      path.append(line[0])
    m = step['maneuver']
    action = turn_text(m, 'zh')
    kind = m.get('type')
    if kind == 'arrive':
      action = '抵達目的地'
    elif kind == 'depart':
      action = '出發'
    elif kind in ('roundabout', 'rotary') and m.get('exit'):
      action = '圓環第%d出口' % m['exit']
    elif kind in ('exit roundabout', 'exit rotary'):
      action = '駛出圓環'
    steps.append({'at': len(path)-1, 'type': kind, 'modifier': m.get('modifier', ''),
                  'road': step.get('name', '')[:96], 'action': action, 'seconds': round(step['duration'], 2)})
    for p in line[1:]:
      if p != path[-1]:
        path.append(p)
  if not 2 <= len(path) <= 65000 or not all(map(valid_xy, path)) or not steps:
    raise ValueError('invalid geometry')
  profile = route['legs'][0].get('annotation', {}).get('srProfile', [])
  return {'path': path, 'steps': steps, 'duration': round(route['duration']), 'distance': round(route['distance']),
          'style': style, 'profile': profile, '_display_shape143': _display_shape143(route['legs'][0]['steps'], path)}


class Service:
  def __init__(self, root):
    self.data = NavigationData(root)
    self.router = OfflineRouter(root)
    self.traffic = Traffic()
    self.parking143 = Parking143(root, self.traffic)
    self.lock = asyncio.Lock()
    self.clients = self.mac_clients = 0
    self.feed = Feed()
    self.check = AutoCheck(self.feed)
    self.key_path = secure.KEY_FILE
    self.mac_key_path = self.key_path.with_name('sr-mac116.key')
    self.mac = mac116.Broker()
    self.energy = EnergyReader()
    self.obd = ObdReader()
    self.fault_reader = FaultReader()
    self.generation = 0
    self.waiter = None
    self.idle = None

  def display_prefs(self, req):
    # Only called over the authenticated channel. Never persist trip or GNSS data.
    path = self.key_path.with_name('sr113-display.json')
    flags = ('light','overhead','show3d','showCars','showPrediction','lite','stable','road106','lanes113')
    def clean(obj):
      if not isinstance(obj,dict):
        raise ValueError()
      prefs = {k:obj[k] for k in flags if type(obj.get(k)) is bool}
      zoom = obj.get('zoom')
      if type(zoom) in (int,float) and .65 <= zoom <= 2.4:
        prefs['zoom'] = zoom
      return prefs
    if 'prefs' in req:
      prefs = clean(req['prefs'])
      if not prefs:
        raise ValueError()
      sr_pair.replace(path,json.dumps(prefs).encode())
    else:
      try:
        prefs = clean(json.loads(path.read_bytes()))
      except (OSError,ValueError):
        prefs = {}
    return {'prefs':prefs}

  def rest(self):
    if not self.lock.locked():
      self.router.close()

  async def handle(self, app, req):
    op = req['op']
    if op in ('choices','route') and req.get('traffic') is True:
      self.traffic.start(app.get('http'))
    if op == 'status':
      return dict(await asyncio.to_thread(self.data.status), roadState=self.traffic.status())
    if self.lock.locked() or self.data.task and not self.data.task.done():
      return {'error': 'busy'}
    if op == 'install':
      if self.feed.snapshot().get('state') == 'active':
        return {'error': 'busy'}
      if req.get('confirm') is not True:
        return {'error': 'confirm'}
      self.rest()
      self.data.start(app['http'])
      return {'stage': 'downloading'}
    if op not in ('search', 'choices', 'route'):
      return {'error': 'unknown'}
    start, end = req.get('start'), req.get('end')
    bearing = req.get('heading')
    if start is not None and not valid_xy(start):
      return {'error': 'coordinates'}
    if bearing is not None and (type(bearing) not in (int, float) or not 0 <= bearing < 360):
      return {'error': 'bearing'}
    async with self.lock:
      if op == 'search':
        q = req['query']
        if not isinstance(q, str) or not 2 <= len(q.strip()) <= 80:
          return {'error': 'query'}
        return {'places': await asyncio.to_thread(search, self.data.root, q, start)}
      if not valid_xy(start) or not valid_xy(end):
        return {'error': 'coordinates'}
      if not self.router.available():
        return {'error': 'missing'}
      try:
        if op == 'choices':
          detail = req.get('traffic') is True
          found = await asyncio.to_thread(self.router.ask, 'choices', points=[start, end], bearing=bearing, detail=detail)
          if found and detail:
            if not self.traffic.sources and self.traffic.task:
              await asyncio.wait([self.traffic.task], timeout=2.)
            found = await asyncio.to_thread(apply_choices, found, self.traffic.sources)
          return {'choices': found} if found else {'error': 'no_route'}
        if req['style'] not in STYLES:
          return {'error': 'style'}
        return await asyncio.to_thread(directions, self.router, [start, end], bearing, req['style'])
      finally:
        if self.idle:
          self.idle.cancel()
        self.idle = asyncio.get_running_loop().call_later(120, self.rest)

  async def next_plan(self, request):
    # Opt-in one-shot observation by the local replay tool only. No route history.
    if request.remote not in ('127.0.0.1', '::1') or request.headers.get('Origin') or request.headers.get('X-SR-Replay') != '1':
      raise web.HTTPForbidden()
    if self.waiter is not None:
      raise web.HTTPConflict()
    self.waiter = asyncio.get_running_loop().create_future()
    try:
      plan = await asyncio.wait_for(self.waiter, 60)
      return web.json_response(plan, headers={'Cache-Control': 'no-store'})
    except TimeoutError:
      raise web.HTTPRequestTimeout() from None
    finally:
      self.waiter = None

  async def traffic_web(self, request):
    if request.method == 'POST':
      if (request.remote not in ('127.0.0.1','::1') or request.headers.get('X-SR-Traffic') != '112'
          or request.host.split(':')[0] not in ('localhost','127.0.0.1')
          or request.headers.get('Origin') != request.scheme+'://'+request.host):
        raise web.HTTPForbidden()
      try:
        self.traffic.configure(await request.json())
      except (ValueError,TypeError,AttributeError,OSError):
        raise web.HTTPBadRequest() from None
      self.traffic.start(request.app.get('http'))
    return web.json_response(self.traffic.status(),headers={'Cache-Control':'no-store'})

  async def guidance(self, request):
    # Private consumer interface. Never expose another navigation session to a browser or LAN client.
    if request.remote not in ('127.0.0.1', '::1') or request.headers.get('Origin') or request.headers.get('X-SR-Guidance') != '1':
      raise web.HTTPForbidden()
    if request.headers.get('X-SR-Exit') == '1':
      report = request.headers.get('X-SR-Exit-Diag') == '1'
      return web.json_response(self.feed.exit_snapshot(diag=True) if report else self.feed.exit_snapshot(),
                               headers={'Cache-Control': 'no-store'})
    token = request.headers.get('X-SR-Observe')
    data = self.feed.snapshot() if token is None else self.feed.observe(token)
    return web.json_response(data, headers={'Cache-Control': 'no-store'})

  def _add_meters(self, display, params, req, next_corners):
    """Merge optional readings into a paired instrument reply, keeping the scene cache unchanged."""
    if params is None:
      return next_corners
    samples = {}

    def add(name, reader, *args, **kwargs):
      try:
        value = reader(*args, **kwargs)
      except Exception:
        return  # A failed source must not interrupt GPS or the other instruments.
      if value is not None:
        samples[name] = value

    add('ev', self.energy.read)
    add('lights', self.energy.lights)
    if req.get('diagnostics139') is True:
      add('obd', self.obd.read, params)
    # Only explicitly opted-in viewers receive the two permitted raw frames.
    if req.get('corners139') is True:
      now = asyncio.get_running_loop().time()
      if now >= next_corners:
        add('corners', self.energy.lights, corners=True)
        if 'corners' in samples:
          next_corners = now + .5
    if samples:
      display['meters'] = {**display.get('meters', {}), **samples}
    return next_corners

  async def connect(self, request):
    ip = ipaddress.ip_address(request.remote or '0.0.0.0')
    if not (ip.is_private or ip.is_link_local) or request.headers.get('Origin') != 'http://localhost':
      raise web.HTTPForbidden()
    encrypted = request.path == '/ws/sr110'
    protocol = secure.PROTOCOL if encrypted else PROTOCOL
    mac = encrypted and request.headers.get('Sec-WebSocket-Protocol') == mac116.PROTOCOL
    if mac:
      protocol = mac116.PROTOCOL
    key_path = self.mac_key_path if mac else self.key_path
    secret = secure.read_key(key_path)
    if encrypted != (secret is not None):
      raise web.HTTPForbidden()
    # A persistent observer must not displace the navigation, route handoff,
    # background GPS or search sockets. Allow one Mac reconnect in flight.
    if request.headers.get('Sec-WebSocket-Protocol') != protocol or (self.mac_clients >= 2 if mac else self.clients >= 4):
      raise web.HTTPForbidden()
    ws = web.WebSocketResponse(protocols=(protocol,), max_msg_size=5600 if encrypted else 4096, receive_timeout=65)
    if mac:
      self.mac_clients += 1
    else:
      self.clients += 1
    plan = None
    generation = 0
    owner = object()
    next_corners = 0.
    overlay = None
    try:
      await ws.prepare(request)
      channel = None
      if encrypted:
        challenge = secure.secrets.token_hex(16)
        await ws.send_str(challenge)
        client = await ws.receive_str(timeout=5)
        channel = secure.Channel(secret, challenge, client)
      async for msg in ws:
        if secure.read_key(key_path) != secret:
          break
        if msg.type != web.WSMsgType.TEXT:
          break
        key = None
        try:
          if channel:
            try:
              req = channel.receive(msg.data)
            except Exception:
              break
          else:
            req = msg.json()
          key = req['id']
          if type(key) is not int:
            break
          if mac:
            # A separate physical approval and key grant no access to GPS, plans or commands.
            if req['op'] != 'macVision116':
              break
            result = await self.mac.poll(owner, req, request.app)
          elif req['op'] == 'progress':
            result = self.feed.update(owner, plan, generation, req) if plan else {'error': 'no_plan'}
            if channel and result.get('state') == 'active':
              self.feed.data['paired'] = True
              result['check'] = self.check.status(plan)
              if overlay:
                overlay.tick(plan,result,request.app.get('http'),self.feed.data)
            if (result.get('error') and result['error'] != 'occupied') or result.get('state') in ('end', 'arrived', 'amap', 'closed'):
              self.feed.release(owner)
              plan = None
            self.check.changed()
          elif req['op'] == 'gps116' and channel and plan is None:
            # Only the paired channel may ask for a raw fix. Share the cockpit's on-demand reader.
            read = request.app.get('sr_measured_fix')
            # Keep the paired display stream alive across a receiver fault.
            # SR125 disconnects for one minute if 'fix' is missing or 'error' is set.
            try:
              fix = read() if read else None
              if fix is not None:
                json.dumps(fix, allow_nan=False)
            except Exception:
              fix = None
            result = {'fix': fix}
            if 'gnss144' in req:
              try:
                from openpilot.system.ubloxd.sr_gnss144 import paired
                result['gnss144'] = paired(req['gnss144'], req.get('quality144'))
              except Exception:
                result['gnss144'] = {'error': 'unavailable'}
            if req.get('instruments') is not True:
              self.mac.release(owner)
            if req.get('instruments') is True:
              from .scene116 import snapshot
              # Never let optional camera support interrupt the GPS channel.
              try:
                result['display'] = snapshot(request.app, req, self.mac, owner)
              except Exception:
                result['display'] = {'status': 'unavailable'}
              if req.get('scene') is True and req.get('paint144') is True and result['display'].get('status') == 'ok':
                with contextlib.suppress(Exception):
                  if __package__ == "sr108":
                    from paint144 import recent
                  else:
                    from ..paint144 import recent
                  result['display']['paint144'] = recent()
              next_corners = self._add_meters(result['display'], request.app.get('params'), req, next_corners)
          elif req['op'] == 'parking143' and channel and plan is None:
            result = await self.parking143.query(request.app.get('http'), req)
          elif req['op'] == 'dtc139' and channel and plan is None:
            result = {'dtc': await self.fault_reader.read(request.app, req, self.energy.parked)}
          elif req['op'] == 'display113' and channel and plan is None:
            result = await asyncio.to_thread(self.display_prefs, req)
          elif req['op'] in ('mapCheck116', 'mapUpdate116') and channel and plan is None:
            if self.lock.locked() or (self.data.task and not self.data.task.done()) or self.feed.snapshot().get('state') == 'active':
              result = {'error':'busy'}
            elif req['op'] == 'mapCheck116':
              async with self.lock:
                result = await self.data.check(request.app['http'])
            elif req.get('confirm') is True and self.data.offer and self.data.offer == req.get('offer'):
              self.rest()
              self.data.start(request.app['http'], newer=True)
              result = {'stage':'downloading'}
            else:
              result = {'error':'confirm'}
          elif req['op'] == 'traffic_settings' and channel and plan is None:
            self.traffic.configure(req)
            self.traffic.start(request.app.get('http'))
            result = {'roadState': self.traffic.status()}
          elif plan is not None:
            result = {'error': 'progress_only'}
          else:
            if not channel:
              req.pop('traffic',None)
            result = await self.handle(request.app, req)
            if 'path' in result and req.get('sync') == 1:
              self.generation += 1
              generation = self.generation
              try:
                plan = await asyncio.to_thread(Plan, result)
                overlay = OnRoute(self.traffic) if req.get('traffic') is True else None
                result = dict(result, sync=1, generation=generation)
              except (ValueError, KeyError, TypeError, IndexError):
                # Unsupported navigation metadata must not break the existing display.
                plan = None
        except Exception:
          self.feed.release(owner, 'invalid')
          self.check.changed()
          plan = None
          result = {'error': 'failed'}
        if secure.read_key(key_path) != secret:
          break
        response = {'id': key, **result}
        if '_display_shape143' in response:
          _display_route143(response)
        if channel:
          try:
            from openpilot.selfdrive.vasm.hud import packet
            if 'fix' in result and (dm := packet()):
              response['dmWindow'] = dm
          except Exception:
            pass  # Optional indicators must never interrupt display transport.
          wire = await asyncio.to_thread(channel.reply, response)
          if mac and 'pair' in result and (not self.mac.pending or not self.mac.demand()
              or not mac116.permitted(request.app) or secure.read_key(key_path) != secret):
            break
          await ws.send_str(wire)
          if mac:
            # Do not retain image bytes while waiting for the next request.
            del result, response, wire
            continue
        else:
          await ws.send_json(response)
        if 'path' in result and self.waiter is not None and not self.waiter.done():
          # Replay only the delivered plan, after display normalization. Exclude
          # the request id, optional driver-monitor metadata and internal shape flag.
          self.waiter.set_result({k: v for k, v in response.items() if k not in ('id', 'dmWindow')})
    except (TimeoutError, ConnectionError, ValueError, TypeError, OSError):
      pass
    finally:
      self.mac.release(owner)
      self.feed.release(owner)
      self.check.changed()
      if mac:
        self.mac_clients -= 1
      else:
        self.clients -= 1
      if overlay and overlay.task:
        overlay.task.cancel()
    return ws

  async def shutdown(self, app):
    self.energy.close()
    await self.obd.close()
    await self.mac.close()
    if self.waiter is not None and not self.waiter.done():
      self.waiter.cancel()
    await self.traffic.close()
    await self.check.stop()
    await self.data.cancel()
    if self.idle:
      self.idle.cancel()
    async with self.lock:
      self.router.close()


def register(app, root=ROOT):
  from .discover import Pairing, beacon
  service = Service(root)
  app.cleanup_ctx.append(beacon)
  app.router.add_get('/ws/sr108', service.connect)
  app.router.add_get('/ws/sr110', service.connect)
  app.router.add_post('/api/sr108/next-plan', service.next_plan)
  app.router.add_post('/api/sr108/guidance', service.guidance)
  app.router.add_post('/api/sr111/pair', Pairing(service).handle)
  app.router.add_get('/api/sr112/traffic', service.traffic_web)
  app.router.add_post('/api/sr112/traffic', service.traffic_web)
  app.on_cleanup.insert(0, service.shutdown)
