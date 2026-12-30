"""Read-only Taiwan traffic overlay. Never modify control, limits or the Valhalla graph."""
import asyncio
import contextlib
from datetime import datetime
import json
import math
from pathlib import Path
import re
import time
import socket
import ssl
import sqlite3
from email.utils import parsedate_to_datetime
import xml.etree.ElementTree as ET

import aiohttp

from openpilot.selfdrive.carrot import sr_pair

CONFIG = Path('/data/carrot/private/sr112.json')
TDX = 'https://tdx.transportdata.tw/api/basic/v2/Road/Traffic/'
TOKEN = 'https://tdx.transportdata.tw/auth/realms/TDXConnect/protocol/openid-connect/token'
PUBLIC = 'https://tisvcloud.freeway.gov.tw/history/motc20/'
TTL = 180
CELL = 180


def stamp(value):
  try:
    dt = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
    return dt.timestamp() if dt.tzinfo else 0
  except (ValueError, OverflowError, OSError):
    return 0


def records(raw):
  """Accept agency XML and both flat and nested TDX JSON."""
  if raw.lstrip(b'\xef\xbb\xbf \r\n\t').startswith(b'<'):
    if b'<!DOCTYPE' in raw or b'<!ENTITY' in raw:
      raise ValueError('unexpected DTD')
    root = ET.fromstring(raw)
    for node in root.iter():
      node.tag = node.tag.split('}')[-1]
    updated = root.findtext('UpdateTime')
    for item in root.iter():
      if item.find('SectionID') is not None:
        yield {child.tag: child.text for child in item}, updated
    return

  def walk(obj, updated=None):
    if isinstance(obj, dict):
      updated = obj.get('UpdateTime', updated)
      if 'SectionID' in obj:
        yield obj, updated
      else:
        for child in obj.values():
          if isinstance(child, (dict, list)):
            yield from walk(child, updated)
    elif isinstance(obj, list):
      for child in obj:
        yield from walk(child, updated)
  yield from walk(json.loads(raw))


def lines(geometry):
  if isinstance(geometry, dict):
    rows = geometry.get('coordinates', [])
    return rows if geometry.get('type') == 'MultiLineString' else [rows]
  if not isinstance(geometry, str):
    return []
  return [[part.strip().split() for part in line.split(',')] for line in re.findall(r'\(([^()]+)\)', geometry)]


def xy(lon, lat):
  return (lon-120)*101000, (lat-24)*110900


def build(raw):
  grid = {}
  for row, _ in records(raw):
    sid = str(row['SectionID']).strip()
    for line in lines(row.get('Geometry')):
      last = None
      for pair in line:
        try:
          lon, lat = float(pair[0]), float(pair[1])
          if not (118 <= lon <= 123 and 21 <= lat <= 27):
            raise ValueError()
        except (TypeError, ValueError, IndexError, KeyError):
          last = None
          continue
        point = xy(lon, lat)
        if last:
          x, y = last
          dx, dy = point[0]-x, point[1]-y
          length = math.hypot(dx, dy)
          if .5 < length < 2500:
            edge = (x, y, dx/length, dy/length, length, sid)
            for i in range(math.floor((min(x,point[0])-15)/CELL), math.floor((max(x,point[0])+15)/CELL)+1):
              for j in range(math.floor((min(y,point[1])-15)/CELL), math.floor((max(y,point[1])+15)/CELL)+1):
                grid.setdefault((i,j), []).append(edge)
        last = point
  if not grid:
    raise ValueError('no shapes')
  return grid


def speeds(raw, now):
  result = {}
  for row, updated in records(raw):
    sid = str(row['SectionID']).strip()
    measured = stamp(row.get('DataCollectTime') or row.get('EndTime') or updated)
    try:
      speed = float(row.get('TravelSpeed'))
    except (ValueError, TypeError):
      continue
    if (0 < speed <= 170 and 0 <= now-measured < TTL and measured > result.get(sid,(0,0))[1]):
      result[sid] = (speed, measured)
  return result


def match(sources, point, heading, now):
  x, y = point
  cell = math.floor(x/CELL), math.floor(y/CELL)
  nearest = {}
  for name, grid, values in sources:
    for a,b,u,v,length,sid in grid.get(cell, ()):
      if u*heading[0]+v*heading[1] < .93:
        continue
      along = max(0., min(length, (x-a)*u+(y-b)*v))
      gap = math.hypot(x-a-u*along, y-b-v*along)
      key = name, sid
      if gap <= 14. and gap < nearest.get(key, (15.,None))[0]:
        nearest[key] = gap, values.get(sid)
  if not nearest:
    return None
  best = min(nearest, key=lambda k: nearest[k][0])
  gap, sample = nearest[best]
  if not sample or not 0 <= now-sample[1] < TTL or any(k != best and d[0]-gap < 4 for k,d in nearest.items()):
    return None
  return best, sample


def estimate(path, steps, sources, now):
  """Integrate only sustained, direction-matched sections. Preserve offline turn costs."""
  if not sources:
    return None
  distances = [0.]
  for a,b in zip(path,path[1:]):
    distances.append(distances[-1]+math.hypot((a[0]-b[0])*111320*math.cos(math.radians(b[1])),(a[1]-b[1])*110900))
  runs = []
  for step,nxt in zip(steps,steps[1:]):
    i,j = step['at'],nxt['at']
    length = distances[j]-distances[i]
    if length <= 0 or step['seconds'] <= 0:
      continue
    base = step['seconds']/length
    for k in range(i,j):
      x,y = xy(*path[k])
      a,b = xy(*path[k+1])
      d = math.hypot(a-x,b-y)
      if d < .1:
        continue
      n = min(64, math.ceil(d/45))
      size = (distances[k+1]-distances[k])/n
      for m in range(n):
        f = (m+.5)/n
        found = match(sources,(x+(a-x)*f,y+(b-y)*f),((a-x)/d,(b-y)/d),now)
        if not found:
          continue
        key, (speed, measured) = found
        start = distances[k]+size*m
        pace = 3.6/max(3., speed)
        delay = max(0., pace-base)*size
        if runs and runs[-1][0] == key and abs(start-runs[-1][2]) < .01:
          runs[-1][2] = start+size
          runs[-1][3] += delay
          runs[-1][4] += size*base
        else:
          runs.append([key,start,start+size,delay,size*base,measured,speed])
  covered = extra = 0.
  until = now+TTL
  bands, feeds = [], set()
  for (name,_),start,end,delay,normal,measured,speed in runs:
    if end-start < 90:
      continue
    until = min(until,measured+TTL)
    covered += end-start
    extra += delay
    ratio = normal/max(.001, normal+delay)
    level = 3 if ratio < .35 else 2 if ratio < .6 else 1 if ratio < .85 else 0
    feeds.add(name)
    bands.append([round(start),round(end),level,round(delay,1),round(speed,1)])
  if not bands or len(bands)>1600:
    return None
  return dict(bands=bands, extra=round(extra), metres=round(distances[-1]), sources=sorted(feeds),
              coverage=max(1,min(100,round(100*covered/distances[-1]))), until=until)


class TrafficError(ValueError):
  def __init__(self, cause, status=0, retry=0):
    super().__init__(cause)
    self.cause, self.status, self.retry = cause, status, retry


def reason(exc):
  # Only return constant error categories. aiohttp errors and OAuth error
  # descriptions can contain request URLs, user data or server response text.
  if isinstance(exc, TrafficError):
    return exc
  if isinstance(exc, asyncio.TimeoutError):
    return TrafficError('timeout')
  if isinstance(exc, (ssl.SSLError, aiohttp.ClientSSLError)):
    return TrafficError('tls')
  if isinstance(getattr(exc, 'os_error', exc), socket.gaierror):
    return TrafficError('dns')
  if isinstance(exc, (OSError, aiohttp.ClientError)):
    return TrafficError('network')
  return TrafficError('invalid')


def retry_delay(value):
  try:
    seconds = int(value) if value.isdigit() else math.ceil(parsedate_to_datetime(value).timestamp()-time.time())
    return max(60, min(86400, seconds))
  except (TypeError, ValueError, OverflowError, OSError):
    return 60


def credential(value):
  if not isinstance(value, str) or len(value)>1024:
    raise ValueError()
  # Pasting from a line-wrapped browser field may introduce whitespace,
  # BOM or a zero-width separator. Preserve case, punctuation and literal +.
  value = re.sub(r'[\s\u200b\u200c\u200d\u2060\ufeff]', '', value)
  if not 1 <= len(value) <= 256 or not value.isascii() or not value.isprintable():
    raise ValueError()
  return value


async def download(http, url, token=None, form=None):
  headers = {'Authorization':'Bearer '+token} if token else {}
  async with http.request('POST' if form else 'GET',url,data=form,headers=headers,
                          timeout=aiohttp.ClientTimeout(total=12),allow_redirects=False) as response:
    if response.status != 200:
      code = response.status
      cause = {401:'unauthorized', 403:'forbidden', 429:'rate_limit'}.get(code, 'http')
      if form and code in (400,401,403):
        with contextlib.suppress(ValueError,TypeError,AttributeError,aiohttp.ClientError,asyncio.TimeoutError):
          err = json.loads(await response.content.read(4096)).get('error')
          if err in ('invalid_client','invalid_request','unauthorized_client'):
            cause = err
      raise TrafficError(cause, code, retry_delay(response.headers.get('Retry-After','')) if code==429 else 0)
    body = bytearray()
    async for part in response.content.iter_chunked(65536):
      body.extend(part)
      if len(body) > (65536 if form else 32*1024*1024):
        raise TrafficError('too_large',200)
    return bytes(body)


def accumulate(path, sources):
  # Only public section speeds. No selected route, personal fixes or vehicle identifiers.
  path.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
  with contextlib.closing(sqlite3.connect(path,timeout=1.)) as db, db:
    db.execute('CREATE TABLE IF NOT EXISTS profile (network TEXT, sid TEXT, slot INTEGER, n INTEGER, pace REAL, stamp INTEGER, PRIMARY KEY(network,sid,slot))')
    rows = []
    now = time.time()
    for name,_,values in sources:
      for sid,(speed,ts) in values.items():
        if 0 <= now-ts < TTL:
          dt = time.gmtime(ts+8*3600)
          rows.append((name,sid,dt.tm_hour+24*(dt.tm_wday>=5),3.6/max(3.,speed),int(ts)))
    db.executemany('''INSERT INTO profile VALUES(?,?,?,1,?,?)
      ON CONFLICT(network,sid,slot) DO UPDATE SET
      pace=(profile.pace*min(profile.n,29)+excluded.pace)/(min(profile.n,29)+1),
      n=min(profile.n+1,30),stamp=excluded.stamp WHERE excluded.stamp>profile.stamp''', rows)
    db.execute('DELETE FROM profile WHERE stamp<?',(int(now)-30*86400,))
    return db.execute('SELECT COUNT(*) FROM profile').fetchone()[0]


class Traffic:
  def __init__(self,path=CONFIG):
    self.path = path
    self.config = {'mode':'public'}
    try:
      self.config = json.loads(path.read_text())
    except FileNotFoundError:
      pass
    except (OSError,ValueError):
      self.config = {'mode':'off'}
    self.sources, self.grids = (), {}
    self.version = 0
    self.generation = object()
    self.task = None
    self.token = None
    self.retry = self.expiry = 0.
    self.state = 'idle'
    self.tdx = 'idle'
    self.diag = {}
    self.calls = []
    self.blocked = 0.
    self.auth_status = self.reauth = self.attempts = 0
    self.saved = self.profile_count = 0

  def interval(self):
    # SR112 installations keep 60s until the owner selects economy.
    return 120 if self.config.get('mode') == 'tdx' and self.config.get('interval') == 120 else 60

  def status(self):
    now = time.time()
    fresh = [name for name,_,data in self.sources if any(0 <= now-t < TTL for _,t in data.values())]
    result = dict(interval=self.interval(), mode=self.config.get('mode'),state='live' if fresh else self.state if self.state != 'live' else 'stale',
                sources=fresh,tdx=self.tdx,profile_count=self.profile_count)

    if result['mode']=='tdx':
      if self.state=='loading':
        result['state']='loading'
      if self.diag:
        result['tdxDiag'] = dict(self.diag, retry_sec=max(0, math.ceil(self.blocked-time.monotonic())))
    return result

  def configure(self, data):
    mode = data.get('mode')
    if mode not in ('off','public','tdx'):
      raise ValueError()
    config = {'mode':mode}
    if mode=='tdx':
      interval = data.get('interval', 60)
      if type(interval) is not int or interval not in (60, 120):
        raise ValueError()
      config['interval'] = interval
      if data.get('reuse') is True and self.config.get('mode') == 'tdx':
        data = self.config
      for key in ('client_id','client_secret'):
        config[key] = credential(data.get(key))
    if config!=self.config:
      sr_pair.replace(self.path,json.dumps(config).encode())
    if mode=='tdx' and self.config.get('mode')=='tdx' and all(config[k]==self.config.get(k) for k in ('client_id','client_secret')):
      # Manual checks and cadence changes share a token, in-flight job, valid
      # geometry and rate limits. An active refresh must not be duplicated.
      self.config = config
      self.retry = self.blocked
      return
    if self.task:
      self.task.cancel()
    version, calls, blocked = self.version, self.calls, self.blocked
    self.__init__(self.path)
    self.version, self.calls, self.blocked = version+1, calls, blocked

  async def access(self,http):
    if self.token and time.monotonic()<self.expiry:
      return self.token
    self.stage = 'auth'
    self.auth_status = 0
    try:
      form = dict(grant_type='client_credentials',client_id=credential(self.config.get('client_id')),
                  client_secret=credential(self.config.get('client_secret')))
    except ValueError:
      raise TrafficError('missing') from None
    raw = await download(http,TOKEN,form=form)
    self.auth_status = 200
    doc = json.loads(raw)
    token = doc['access_token']
    if not isinstance(token,str) or not token or not token.isascii() or not token.isprintable() or ' ' in token:
      raise TrafficError('invalid',200)
    lifetime = int(doc['expires_in'])
    if lifetime<=0:
      raise TrafficError('invalid',200)
    self.expiry = time.monotonic()+lifetime-min(90,lifetime//5)
    self.token = token
    return token

  async def data(self,http,url,token):
    if not token:
      return await download(http,url)
    while True:
      now = time.monotonic()
      self.calls = [at for at in self.calls if now-at<60]
      if len(self.calls)>=5:
        raise TrafficError('rate_limit',0,math.ceil(60+self.calls[0]-now))
      self.calls.append(now)
      self.attempts += 1
      try:
        return await download(http,url,self.token)
      except TrafficError as err:
        if err.status!=401:
          raise
        self.token, self.expiry = None, 0.
        if self.reauth:
          raise
        self.reauth += 1
        stage = self.stage
        await self.access(http)
        self.stage = stage

  async def geometry(self, http, url, name, token):
    # Only cache validated public geometry. Credentials, destinations and live speeds never enter this file.
    path = self.path.with_name('section-' + name + '.cache')
    if token:
      try:
        st = path.stat()
        age = time.time() - st.st_mtime
        if 0 <= age < 86400 and st.st_size <= 32*1024*1024:
          return time.monotonic()-age, await asyncio.to_thread(lambda: build(path.read_bytes()))
      except (OSError, ValueError, TypeError, KeyError, AttributeError, ET.ParseError):
        pass
    raw = await self.data(http, url, token)
    grid = await asyncio.to_thread(build, raw)
    if token:
      with contextlib.suppress(OSError):
        await asyncio.to_thread(sr_pair.replace, path, raw)
    return time.monotonic(), grid

  async def source(self,http,name,token=None):
    urls = [TDX+k+'/'+name+'?$format=JSON' for k in ('SectionShape','Live')] if token else [
      PUBLIC+'SectionShape.xml',PUBLIC+'LiveTraffic.xml']
    self.stage = 'shape'
    if name not in self.grids or time.monotonic()-self.grids[name][0]>=86400:
      self.grids[name] = await self.geometry(http,urls[0],name,token)
    self.stage = 'live'
    values = await asyncio.to_thread(speeds,await self.data(http,urls[1],token),time.time())
    if not values:
      raise TrafficError('no_fresh',200)
    return name,self.grids[name][1],values

  def diagnostic(self, stage, dataset, started, err=None):
    return dict(stage=stage, dataset=dataset, cause=err.cause if err else 'ok', http=err.status if err else 200,
                auth_http=self.auth_status, token_retries=self.reauth, calls=self.attempts,
                elapsed_ms=max(0, round((time.monotonic()-started)*1000)))

  async def refresh(self,http):
    generation = self.generation
    try:
      sources = []
      if self.config['mode']=='tdx':
        start = time.monotonic()
        self.auth_status = self.reauth = self.attempts = 0
        error = None
        for dataset in ('Freeway','Highway'):
          try:
            if self.blocked>time.monotonic():
              self.stage = 'config'
              raise TrafficError('rate_limit')
            token = await self.access(http)
            sources.append(await self.source(http,dataset,token))
          except Exception as exc:
            err = reason(exc)
            if self.stage=='auth' and err.status:
              self.auth_status = err.status
            if err.retry:
              self.blocked = max(self.blocked,time.monotonic()+err.retry)
            stop = self.stage in ('auth','config') or err.status==401 or err.cause=='rate_limit'
            if error is None or stop:
              error = (self.stage,'all' if self.stage in ('auth','config') else dataset,err)
            if stop:
              break
        self.tdx = 'ok' if len(sources)==2 else 'partial' if sources else 'failed'
        stage, dataset, err = error or ('ready','all',None)
        self.diag = self.diagnostic(stage,dataset,start,err)
      if not any(entry[0]=='Freeway' for entry in sources):
        with contextlib.suppress(Exception):
          sources.append(await self.source(http,'Public'))
      self.sources = tuple(sources)
      self.state = 'live' if sources else 'unavailable'
      self.version += 1
      if sources and time.monotonic()>=self.saved:
        self.saved = time.monotonic()+900
        with contextlib.suppress(OSError,sqlite3.Error):
          self.profile_count = await asyncio.to_thread(accumulate,self.path.with_name('traffic-hours.db'),self.sources)
    finally:
      if self.generation is generation:
        self.retry = max(self.blocked if self.config['mode']=='tdx' else 0, time.monotonic()+self.interval())

  def start(self,http):
    if not http and self.config['mode']=='tdx' and not self.diag:
      self.tdx, self.state = 'failed','unavailable'
      self.diag = self.diagnostic('config','all',time.monotonic(),TrafficError('network'))
    if http and self.config['mode']!='off' and time.monotonic()>=self.retry and (not self.task or self.task.done()):
      self.state = 'loading'
      self.diag = {}
      self.task = asyncio.create_task(self.refresh(http))

  async def close(self):
    if self.task:
      self.task.cancel()
      with contextlib.suppress(asyncio.CancelledError):
        await self.task

def apply_choices(found, sources):
  now = time.time()
  for row in found:
    shape = row.pop('_path',None)
    steps = row.pop('_steps',None)
    if shape and steps:
      try:
        report = estimate(shape,steps,sources,now)
      except (ValueError,KeyError,TypeError,IndexError,OverflowError):
        report = None
      if report:
        row['traffic'] = report
        row['baseline'] = row['duration']
        row['duration'] += report['extra']
  if any('traffic' in row for row in found):
    found.sort(key=lambda row: row['duration'])
  return found


class OnRoute:
  def __init__(self, cache):
    self.cache = cache
    self.version = -1
    self.task = None
    self.sent = None
    self.data = None
    self.last = -1
    self.report_id = 0

  async def update(self, plan, version):
    try:
      result = await asyncio.to_thread(estimate,plan.geometry['path'],plan.steps,self.cache.sources,time.time())
    except Exception:
      result = None
    if version == self.cache.version:
      self.data = result
      self.report_id += 1

  def tick(self, plan, reply, http, snapshot):
    self.cache.start(http)
    now = time.monotonic()
    if self.version != self.cache.version:
      self.version = self.cache.version
      if self.task:
        self.task.cancel()
      self.data = None
      self.report_id += 1
      if self.cache.sources:
        self.task = asyncio.create_task(self.update(plan,self.version))
    if self.data and self.data['until'] <= time.time():
      self.data = None
      self.report_id += 1
    if self.data:
      ni = snapshot['navInstructionCarrot']
      pos = plan.metres[-1]-ni['distanceRemaining']
      delay = sum(extra*min(1.,max(0.,(b-pos)/(b-a))) for a,b,_,extra,_ in self.data['bands'])
      ni['timeRemaining'] += delay
      snapshot['naviV2']['route']['remainingTimeSec'] = round(ni['timeRemaining'])
    if self.sent != self.report_id or now-self.last >= 30:
      reply['traffic'] = self.data
      reply['roadState'] = self.cache.status()
      self.sent = self.report_id
      self.last = now
