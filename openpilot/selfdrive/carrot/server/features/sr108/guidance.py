"""SR109 navigation data layer. Never publishes to the vehicle message bus."""
from bisect import bisect_left
import heapq
import math
import time
import uuid

LIMIT = 4096
LEASE = 2.0
# Exact reverse mappings only, for the existing carrot_serv.nav_type_mapping.
# Unsupported instructions remain available in navInstructionCarrot, never guessed.
TURN = {
  ('turn', 'left'): 12, ('turn', 'right'): 13, ('turn', 'uturn'): 14,
  ('turn', 'sharp left'): 16, ('turn', 'sharp right'): 19,
  ('turn', 'slight left'): 1000, ('turn', 'slight right'): 1001,
  ('fork', 'left'): 7, ('fork', 'right'): 6,
  ('fork', 'slight left'): 1002, ('fork', 'slight right'): 1003,
  ('off ramp', 'left'): 1006, ('off ramp', 'right'): 1007,
  ('off ramp', 'slight left'): 102, ('off ramp', 'slight right'): 101,
  ('arrive', 'straight'): 201, ('arrive', ''): 201,
}


def bounded(path, anchors):
  """Simplify by local triangle area, never dropping a maneuver or endpoint."""
  n = len(path)
  if n <= LIMIT:
    return path
  keep = {0, n-1, *anchors}
  if len(keep) > LIMIT:
    raise ValueError('too many maneuvers')
  prev = list(range(-1, n-1))
  after = list(range(1, n+1))
  heap = []

  def weigh(i):
    if i in keep:
      return
    a, b = prev[i], after[i]
    x, y = path[i]
    area = abs((path[a][0]-x)*(path[b][1]-y) - (path[a][1]-y)*(path[b][0]-x))
    # Prefer preserving even spacing on collinear stretches.
    heapq.heappush(heap, (area, b-a, i, a, b))

  for i in range(1, n-1):
    weigh(i)
  remaining = n
  while remaining > LIMIT:
    _, _, i, a, b = heapq.heappop(heap)
    if prev[i] != a or after[i] != b:
      continue
    after[a], prev[b], prev[i] = b, a, -2
    remaining -= 1
    weigh(a)
    weigh(b)
  return [p for i, p in enumerate(path) if prev[i] != -2]


class Plan:
  """Server-owned geometry and timing. The client only reports a matched segment and fraction."""
  def __init__(self, plan):
    path, self.steps = plan['path'], plan['steps']
    self.token = uuid.uuid4().hex
    self.geometry = {'path': path, 'steps': self.steps}
    if plan.get('profile'):
      self.geometry['profile'] = plan['profile']
    self.metres = [0.]
    for a, b in zip(path, path[1:]):
      segment = math.hypot((b[0]-a[0])*111320*math.cos(math.radians(b[1])), (b[1]-a[1])*110900)
      self.metres.append(self.metres[-1] + segment)
    indices = [s['at'] for s in self.steps]
    if (not 2 <= len(indices) <= LIMIT or any(type(i) is not int for i in indices) or indices != sorted(indices)
        or indices[0] != 0 or indices[-1] != len(path)-1 or self.metres[-1] < 2
        or self.steps[0]['type'] != 'depart' or self.steps[-1]['type'] != 'arrive'):
      raise ValueError('invalid route')
    self.points = [{'latitude': lat, 'longitude': lon} for lon, lat in bounded(path, indices)]
    self.turns = [self.metres[i] for i in indices]
    self.after = [0.] * len(indices)
    seconds = 0.
    for i in reversed(range(len(indices))):
      s = self.steps[i]
      if not math.isfinite(s['seconds']) or s['seconds'] < 0:
        raise ValueError('invalid time')
      self.after[i] = seconds
      seconds += s['seconds']

  def fields(self, segment, fraction, generation, seq):
    if (type(segment) is not int or not 0 <= segment < len(self.metres)-1 or
        type(fraction) not in (int, float) or not 0 <= fraction <= 1):
      raise ValueError('invalid progress')
    pos = self.metres[segment] + fraction*(self.metres[segment+1] - self.metres[segment])
    index = min(len(self.steps)-1, bisect_left(self.turns, pos+1, lo=1))
    remaining = self.metres[-1] - pos
    turns = [dict(type=s['type'], modifier=s['modifier'], distance=max(0., self.turns[j]-pos))
             for j, s in enumerate(self.steps[index:index+8], index)]
    primary = turns[0]
    portion = min(1., primary['distance']/max(1., self.turns[index]-self.turns[index-1]))
    seconds = self.after[index-1] + self.steps[index-1]['seconds'] * portion
    instruction = dict(maneuverType=primary['type'], maneuverModifier=primary['modifier'],
                       maneuverDistance=primary['distance'], maneuverPrimaryText=self.steps[index]['action'],
                       distanceRemaining=remaining, timeRemaining=seconds, timeRemainingTypical=seconds, allManeuvers=turns)

    def guidance(k):
      if len(turns) <= k:
        return {'meta': {'present': False, 'sequence': seq}}
      m, step = turns[k], self.steps[index+k]
      code = TURN.get((m['type'], m['modifier']))
      return dict(meta=dict(present=code is not None, sequence=seq), distanceM=round(m['distance']),
                  turnType=code if code is not None else -1, mainText=step['action'], nearDirection=step['road'])

    meta = dict(present=True, sequence=seq)
    # Read-only snapshot in the shape consumed by parse_carrot_navi_control.
    # Never populate PRE, speed, vehicle or lane channels from the plan.
    v2 = dict(schemaVersion=1, connected=True, sessionId=f'sr-{generation}', navigationStatus=dict(meta=meta, guidanceActive=True, offRoute=False),
              guidanceCurrent=guidance(0), guidanceNext=guidance(1),
              route=dict(meta=meta, polyline=self.points, remainingDistanceM=round(remaining), remainingTimeSec=round(seconds)))
    return dict(source='valhalla', generation=generation, state='active', sequence=seq, naviV2=v2, navInstructionCarrot=instruction)


class Feed:
  """One WebSocket owns progress. Expiry and release withdraw geometry and turns together."""
  def __init__(self, clock=time.monotonic):
    self.clock = clock
    self.latest = 0
    self.owner = None
    self.plan = None
    self.sequence = 0
    self.deadline = 0.
    self.data = {'state': 'idle'}

  def release(self, owner, reason='disconnected'):
    if self.owner is owner:
      self.owner = None
      self.plan = None
      self.data = {'state': reason}

  def snapshot(self):
    if self.owner is not None and self.clock() >= self.deadline:
      self.release(self.owner, 'expired')
    return self.data

  def observe(self, token):
    """Loopback only. Full geometry once per active plan, then just progress and V2 turns."""
    data = self.snapshot()
    if data['state'] != 'active':
      return data
    result = dict(data, progress=self.progress, token=self.plan.token, deadline=self.deadline)
    if token == self.plan.token:
      route = dict(data['naviV2']['route'])
      route.pop('polyline')
      result['naviV2'] = dict(data['naviV2'], route=route)
    else:
      result['plan'] = self.plan.geometry
    return result

  def exit_snapshot(self, diag=False):
    """Private C4 route evidence. Only a paired, live owner can select a Valhalla plan.

    Progress locates a small window on the server's geometry. Neither the app nor
    the display observer supplies a speed request or a confirmation count.
    """
    # The loopback diagnostic client can distinguish no-route from rejected
    # geometry. A rejection never includes geometry, ownership or a speed.
    def reject(reason):
      return {'reject': reason} if diag else {}

    data = self.snapshot()
    p = self.plan
    if data.get('state') != 'active':
      state = data.get('state')
      if state in ('off_route', 'replanning', 'waiting'):
        return reject(state)
      return reject('route_stale' if state == 'expired' else 'no_route')
    if data.get('paired') is not True:
      return reject('unpaired')
    if data.get('source') != 'valhalla' or self.owner is None or p is None:
      return reject('no_route')
    if self.deadline - self.clock() <= LEASE - 1.2:
      return reject('route_stale')
    i, fraction = self.progress
    pos = p.metres[i] + fraction * (p.metres[i+1] - p.metres[i])
    j = bisect_left(p.turns, pos + 1, lo=1)
    if not 0 < j < len(p.steps)-1:
      return reject('no_exit')
    if not 0 < p.turns[j]-pos <= 850:
      return reject('too_far')
    step = p.steps[j]
    at = step['at']
    if (step['type'] != 'off ramp' or (step['type'], step['modifier']) not in TURN
        or not i < at < p.steps[j+1]['at'] or p.steps[j-1]['at'] == at):
      return reject('not_ramp')
    # Require an exact road -> ramp boundary and an uninterrupted mainline.
    profile = p.geometry.get('profile', [])
    k = bisect_left(profile, at, key=lambda row: row[0])
    if not 0 < k < len(profile) or profile[k][0] != at:
      return reject('no_profile')
    begin, main, rank, use = profile[k-1]
    _, limit, _, link = profile[k]
    if begin > i or rank not in ('motorway', 'trunk') or use != 'road' or link != 'ramp':
      return reject('road_type')
    if type(main) is not int or type(limit) is not int or not 85 < main <= 130 or not 10 <= limit < main or limit % 10:
      return reject('invalid_limit')
    # Bound both the work and the amount of geometry shared over loopback.
    start = max(begin, bisect_left(p.metres, pos-55)-1)
    stop = min(at, bisect_left(p.metres, pos+55))
    if not 0 < stop-start <= 80:
      return reject('geometry')
    window = [[*p.geometry['path'][n], p.metres[n]] for n in range(start, stop+1)]
    return dict(token=p.token, seq=self.sequence, stamp=self.deadline-LEASE, index=at,
                pos=pos, exit=p.turns[j], main=main, limit=limit, window=window)

  def update(self, owner, plan, generation, req):
    self.snapshot()
    if req.get('generation') != generation or type(req.get('sequence')) is not int:
      return {'error': 'invalid'}
    seq = req['sequence']
    state = req.get('state')
    if generation < self.latest or seq <= 0 or (generation == self.latest and (owner is not self.owner or seq <= self.sequence)):
      return {'error': 'stale'}
    if self.owner is not None and owner is not self.owner:
      return {'error': 'occupied'}
    if state in ('end', 'arrived', 'amap', 'closed'):
      self.release(owner, state)
      return {'state': state}
    now = self.clock()
    ttl = LEASE
    if state == 'active':
      age = req.get('ageMs')
      if type(age) not in (int, float) or not 0 <= age < LEASE*1000:
        state = 'waiting'
      else:
        ttl -= age/1000
    if state == 'active':
      data = plan.fields(req.get('segment'), req.get('fraction'), generation, seq)
      self.progress = (req['segment'], req['fraction'])
    elif state in ('waiting', 'off_route', 'replanning'):
      data = dict(state=state, generation=generation, sequence=seq)
    else:
      return {'error': 'state'}
    self.latest, self.owner, self.sequence = generation, owner, seq
    self.deadline = now + ttl
    self.plan = plan if state == 'active' else None
    self.data = data
    return dict(state=state, generation=generation, sequence=seq)
