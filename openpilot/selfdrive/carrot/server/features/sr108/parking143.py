"""Destination parking for the paired SR display. No GPS, route or vehicle writes."""
import asyncio
import contextlib
from datetime import datetime
import json
import math
import re
import sqlite3
import time
import unicodedata

from .places import Places, metres

BASE = 'https://tdx.transportdata.tw/api/basic/v1/Parking/OffStreet/'
CITY = dict(zip(
  '臺北市 新北市 桃園市 臺中市 臺南市 高雄市 基隆市 新竹市 新竹縣 苗栗縣 彰化縣 南投縣 雲林縣 嘉義縣 嘉義市 屏東縣 宜蘭縣 花蓮縣 臺東縣 金門縣 澎湖縣 連江縣'.split(),
  ('Taipei NewTaipei Taoyuan Taichung Tainan Kaohsiung Keelung Hsinchu HsinchuCounty MiaoliCounty '
   'ChanghuaCounty NantouCounty YunlinCounty ChiayiCounty Chiayi PingtungCounty YilanCounty '
   'HualienCounty TaitungCounty KinmenCounty PenghuCounty LienchiangCounty').split(), strict=True))
LABEL = {en: zh for zh, en in CITY.items()}
RADIUS, LIMIT, PAGE, MAX_PAGES, MAX_ROWS = 1000, 16, 3000, 3, 6000
LIVE_MS = 180000
BASIC, LIVE, ENTRY, FEE = 'CarPark', 'ParkingAvailability', 'ParkingEntranceExit', 'ParkingRate'
LISTS = {BASIC: 'CarParks', LIVE: 'ParkingAvailabilities', ENTRY: 'ParkingEntranceExits', FEE: 'ParkingRates'}


def text(value, size=96):
  if isinstance(value, dict):
    value = value.get('Zh_tw') or value.get('En')
  if not isinstance(value, str):
    return ''
  return ' '.join(re.sub(r'[\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]', ' ', value).split())[:size]


def point(value):
  if isinstance(value, dict):
    value = (value.get('PositionLon'), value.get('PositionLat'))
  if not isinstance(value, (list, tuple)) or len(value) != 2:
    return None
  x, y = value
  if type(x) not in (float, int) or type(y) not in (float, int) or not (118 <= x <= 123 and 21 <= y <= 27):
    return None
  return (x, y)


def distance(a, b):
  return metres(a[1], a[0], b[1], b[0])


def city(value):
  value = text(value, 38).replace('台', '臺')
  if value in LABEL:
    return value
  return next((code for label, code in CITY.items() if value.startswith(label)), None)


def number(value):
  if isinstance(value, str) and re.fullmatch(r'[0-9]{1,6}', value):
    value = int(value)
  return value if type(value) is int and 0 <= value <= 100000 else None


def timestamp(value):
  if not isinstance(value, str) or len(value) > 40:
    return None
  try:
    dt = datetime.fromisoformat(value.replace('Z', '+00:00'))
    return int(dt.timestamp() * 1000) if dt.tzinfo else None
  except (ValueError, OverflowError, OSError):
    return None


def hourly(value):
  # Never take the first number out of an ambiguous schedule, discount or monthly charge.
  s = re.sub(r'\s+', '', unicodedata.normalize('NFKC', value))
  m = re.fullmatch(r'(?:一般|小型車|小客車|汽車|自小客車)?(?:計時)?[:：]?(?:每(?:小時|60分鐘)([0-9]{1,3})元|([0-9]{1,3})元/(?:時|小時|60分鐘))[。.]?', s)
  return int(m[1] or m[2]) if m else None


def rates(row):
  label = text(row.get('Description'), 180)
  price = hourly(label)
  rates = row.get('HourlyRates')
  if not isinstance(rates, list):
    return label, price
  cars = [r for r in rates if isinstance(r, dict) and number(r.get('SpaceType')) == 1]
  if len(cars) != 1:
    return label, None
  r = cars[0]
  cost = number(r.get('RatePrice'))
  if (number(r.get('RateQualifier')) != 60 or cost is None or cost > 999 or
      r.get('Restriction') or r.get('RateDescription') or r.get('RestrictionUserType') or
      r.get('StartTime') not in (None, '', '00:00', '00:00:00') or
      r.get('EndTime') not in (None, '', '24:00', '24:00:00') or r.get('ServiceDay') or
      r.get('ParkingTimes') or (label and price != cost)):
    return label, None
  return label or f'小客車每小時 {cost} 元', cost


def dynamic(row):
  # Prefer a passenger-car breakdown. Missing, mixed or contradictory counts stay unknown.
  at = timestamp(row.get('DataCollectTime'))
  service = number(row.get('ServiceStatus'))
  rows = row.get('Availabilities')
  kind, detail = 'all', row
  if rows:
    cars = [r for r in rows if isinstance(r, dict) and number(r.get('SpaceType')) == 1] if isinstance(rows, list) else []
    kind, detail = 'car', cars[0] if len(cars) == 1 else {}
  total = number(detail.get('NumberOfSpaces' if kind == 'car' else 'TotalSpaces'))
  count = number(detail.get('AvailableSpaces', detail.get('AvailableSpace')))
  if (service != 1 or (count is not None and total is not None and count > total)
      or (count and number(row.get('FullStatus')) in (2, 3))):
    count = None
  return at, count, total, service, kind


def entrances(row):
  result = []
  # Exit-only coordinates cannot be used as arrival points.
  for key in ('Entrances', 'EntrancesExits', 'EntranceExits'):
    entries = row.get(key)
    if isinstance(entries, list):
      for item in entries[:12]:
        if isinstance(item, dict) and (xy := point(item.get('Position'))):
          result.append(xy)
  return result


def basic(row):
  xy = point(row.get('CarParkPosition'))
  if not xy or row.get('IsMotorcycle') in (True, 1, '1'):
    return None
  charge = row.get('EVRechargingAvailable')
  charge = True if charge in (1, '1', True) else False if charge in (0, '0', False) else None
  name = text(row.get('CarParkName')) or '停車場'
  return xy, name, text(row.get('Address')), text(row.get('FareDescription'), 180), charge


def parse(kind, raw):
  if len(raw) > 10 * 1024 * 1024:
    raise ValueError('parking size')
  data = json.loads(raw)
  if not isinstance(data, dict):
    raise ValueError('parking format')
  rows = data.get(LISTS[kind])
  if not isinstance(rows, list) or len(rows) > PAGE:
    raise ValueError('parking rows')
  result = {}
  extract = {BASIC: basic, FEE: rates, LIVE: dynamic, ENTRY: entrances}[kind]
  for row in rows:
    if not isinstance(row, dict):
      continue
    key = row.get('CarParkID')
    if type(key) is int:
      key = str(key)
    if not isinstance(key, str) or not key.strip() or len(key) > 80 or text(key) != key:
      continue
    value = extract(row)
    if value is not None:
      result[key] = value
  total = next((n for k in ('TotalCount', '@odata.count', 'Count') if (n := number(data.get(k))) is not None), None)
  return result, len(rows), total


def candidate(key, name, area, xy, d, source):
  return dict(id=key, name=name, area=area, lon=xy[0], lat=xy[1], distanceM=round(d), source=source,
              address=None, fee=None, feeHourly=None, charge=None, total=None, available=None,
              updatedMs=None, entrance=None, spaceKind=None)


def offline(root, center):
  rows, code = [], None
  try:
    with contextlib.closing(Places(root / 'taiwan.places')) as db:
      found = db.nearby('parking', tuple(reversed(center)), limit=80)
      for r in found:
        xy = point((r.get('longitude'), r.get('latitude')))
        if not xy:
          continue
        d = distance(center, xy)
        area = text(r.get('area'))
        if d <= 5000 and not code:
          code = city(area)
        if d <= RADIUS:
          key = 'osm:%.6f,%.6f' % xy
          if not any(row['id'] == key for row in rows):
            rows.append(candidate(key, text(r.get('place_name')) or '停車場', area, xy, d, 'offline'))
      if not code:
        for r in db.nearby('fuel', tuple(reversed(center)), limit=4):
          if r['distance_m'] <= 5000 and (code := city(r.get('area'))):
            break
  except (OSError, sqlite3.Error, TypeError, ValueError, KeyError):
    pass
  return rows, code


def combine(local, code, center, feeds, now):
  online, seen, expired = [], [], False
  for key, (xy, name, address, label, charge) in feeds.get(BASIC, {}).items():
    d = distance(center, xy)
    if d > RADIUS:
      continue
    title = name.replace('臺', '台').replace(' ', '')
    seen.append((title, xy))
    row = candidate('tdx:' + code + ':' + key, name, LABEL[code], xy, d, 'tdx')
    rate, amount = feeds.get(FEE, {}).get(key, ('', None))
    row['fee'] = label or rate or None
    row['feeHourly'] = hourly(label) if label else amount
    if label and rate and row['feeHourly'] != amount:
      row['feeHourly'] = None
    row['charge'], row['address'] = charge, address or None
    points = [p for p in feeds.get(ENTRY, {}).get(key, ()) if distance(xy, p) <= 350]
    if points:
      row['entrance'] = list(min(points, key=lambda p: distance(xy, p)))
    live = feeds.get(LIVE, {}).get(key)
    if live:
      stamp, count, total, state, kind = live
      if stamp is not None and 0 <= now - stamp < LIVE_MS:
        if state in (0, 2):
          continue
        row.update(updatedMs=stamp, available=count, total=total, spaceKind=kind)
      else:
        expired = True
    online.append(row)
  rows = online.copy()
  for r in local:
    name = r['name'].replace('臺', '台').replace(' ', '')
    if not any(distance((r['lon'],r['lat']), xy) <= 15 or
               (name != '停車場' and name == title and distance((r['lon'],r['lat']), xy) <= 80)
               for title, xy in seen):
      rows.append(r)
  rows.sort(key=lambda r: (r['distanceM'], r['source'] != 'tdx', r['id']))
  return rows[:LIMIT], expired and not any(r['available'] is not None for r in online)


class FetchError(Exception):
  pass


class Parking143:
  """One paired-service cache. Keep one city's public records in RAM and never a destination."""
  def __init__(self, root, traffic):
    self.root = root
    self.traffic = traffic
    self.cache = {}
    self.owner = None
    self.busy = False
    self.calls = []
    self.retry = 0.

  async def _fetch(self, http, city_code, kind, skip, generation):
    # The existing TDX client owns OAuth, the shared five-calls/minute budget,
    # redirect rejection and reauthentication. Only the allowlisted city leaves C4.
    tc = self.traffic
    now = time.monotonic()
    self.calls = [t for t in self.calls if now - t < 60]
    if tc.generation is not generation or tc.config.get('mode') != 'tdx':
      raise FetchError('no_key')
    if (now < max(tc.blocked, self.retry) or len(self.calls) >= (4 if tc.retry > now + 60 else 3)
        or sum(now - t < 60 for t in tc.calls) >= 5):
      raise FetchError('quota')
    if tc.task and not tc.task.done():
      raise FetchError('error')
    url = f'{BASE}{kind}/City/{city_code}?$format=JSON&$top={PAGE}&$skip={skip}&$count=true'
    self.calls.append(now)
    token = await tc.access(http)
    if tc.generation is not generation or not token:
      raise FetchError('no_key')
    raw = await tc.data(http, url, token)
    if tc.generation is not generation:
      raise FetchError('no_key')
    return await asyncio.to_thread(parse, kind, raw)

  async def _feed(self, http, code, kind, generation):
    now = time.monotonic()
    cached = self.cache.get(kind)
    if cached and 0 <= now - cached[0] < (60 if kind == LIVE else 14400):
      return cached[1]
    items, skip = {}, 0
    for _ in range(MAX_PAGES):
      page, n, total = await self._fetch(http, code, kind, skip, generation)
      if (not n and total is not None and skip < total) or (n and skip and not page.keys() - items.keys()):
        raise FetchError('error')
      items.update(page)
      skip += n
      if not n or (skip >= total if total is not None else n < PAGE):
        self.cache[kind] = (now, items)
        return items
      if skip >= MAX_ROWS:
        break
    raise FetchError('quota')

  async def _query(self, http, center, code, feeds):
    tc = self.traffic
    generation = tc.generation
    if self.owner != (code, generation):
      self.cache.clear()
      self.owner = (code, generation)
    status = 'ok'
    # A short in-flight road refresh takes priority. Cancellation of this
    # request must never cancel the independent traffic service.
    if tc.task and not tc.task.done():
      await asyncio.wait({tc.task}, timeout=.75)
    for kind in (BASIC, LIVE, ENTRY, FEE):
      # FareDescription in CarPark is the primary fee source. Only use an
      # additional request when a nearby facility lacks that information.
      if kind == FEE and not any(not label and distance(center, xy) <= RADIUS
                                 for xy, _, _, label, _ in feeds[BASIC].values()):
        break
      try:
        feeds[kind] = await self._feed(http, code, kind, generation)
        if kind == BASIC and not any(distance(center, v[0]) <= RADIUS for v in feeds[BASIC].values()):
          break
      except Exception as exc:
        code_http = getattr(exc, 'status', None)
        if isinstance(exc, FetchError):
          cause = str(exc)
        elif code_http in (401, 403) or getattr(exc, 'cause', '') in ('invalid_client', 'unauthorized_client'):
          cause = 'denied'
        elif getattr(exc, 'cause', '') == 'missing':
          cause = 'no_key'
        elif code_http == 429 or getattr(exc, 'cause', '') == 'rate_limit':
          self.retry = time.monotonic() + max(60, min(3600, getattr(exc, 'retry', 0)))
          cause = 'quota'
        else:
          cause = 'error'
        if tc.generation is not generation:
          feeds.clear()
          return 'no_key'
        if kind == BASIC or kind == LIVE or cause in ('denied', 'no_key'):
          status = cause
        if kind == BASIC or cause in ('no_key', 'denied', 'quota'):
          break
    return status

  async def query(self, http, req):
    center = point(req.get('start'))
    explicit = req.get('city')
    code = (explicit if explicit in LABEL else CITY.get(explicit.replace('台', '臺'))) if isinstance(explicit, str) else None
    online = req.get('online', False)
    if (not center or not isinstance(req.get('start'), list) or type(online) is not bool or
        (explicit is not None and not code)):
      return {'parkingStatus':'error', 'parking':[]}
    if self.busy:
      return {'parkingStatus':'error', 'parking':[]}
    self.busy = True
    try:
      try:
        local, nearby_city = await asyncio.wait_for(asyncio.to_thread(offline, self.root, center), 1.2)
      except asyncio.TimeoutError:
        local, nearby_city = [], None
      code = code or nearby_city
      feeds = {}
      status = 'offline'
      if online:
        if self.traffic.config.get('mode') != 'tdx':
          status = 'no_key'
        elif not code:
          status = 'no_city'
        elif http is not None:
          try:
            status = await asyncio.wait_for(self._query(http, center, code, feeds), 9.)
          except asyncio.TimeoutError:
            status = 'error'
      rows, stale = await asyncio.to_thread(combine, local, code, center, feeds, int(time.time() * 1000))
      if status == 'ok' and stale:
        status = 'stale'
      return {'parkingStatus':status, 'parking':rows}
    finally:
      self.busy = False
