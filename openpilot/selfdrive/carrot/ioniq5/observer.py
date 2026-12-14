"""Demand-driven reader. Only a Carrot Web viewer starts this code.
No publishers, parameter writes, actuator methods or control process imports.
"""
from collections import deque
import time

from .coast import CoastAudit
from .curve import observe_curve
from .limits import observe_snapshot
from .turn import TurnAudit, observe_turn

SERVICES = ('controlsState','carState','longitudinalPlan','modelV2','carrotMan')


class Reader:
  def __init__(self, turn=False, dec=False):
    self.turn_enabled = turn
    self.dec_enabled = dec
    self.reset()

  def reset(self):
    self.history = {k:deque(maxlen=8) for k in ('modelV2','carrotMan')}
    self.turn = TurnAudit()
    self.coast = CoastAudit()
    self.last_tick = self.last_plan = 0
    self.d = self.c = {'reason':'waiting'}

  def match(self, key, stamp):
    return next((item for t,item in reversed(self.history[key]) if stamp == t), None)

  def sample(self, sm, now_ns):
    times = sm.logMonoTime
    for key, history in self.history.items():
      if sm.updated[key]:
        stamp = times[key]
        if history and stamp <= history[-1][0]:
          history.clear()
          self.turn.response.reset()
          self.coast.sample()
        if sm.valid[key] and 0 < stamp <= now_ns:
          history.append((stamp,sm[key]))
    tick, stamp = times['controlsState'], times['longitudinalPlan']
    if not sm.updated['controlsState']:
      return None
    if not (tick > self.last_tick and 0 <= now_ns-tick <= 100_000_000
            and 0 < times['carState'] <= now_ns and abs(tick-times['carState']) <= 40_000_000
            and all(sm.valid[k] and sm.alive[k] for k in ('controlsState','carState'))
            and sm['carState'].canValid and not sm['carState'].canTimeout):
      self.reset()
      return None
    if self.last_tick and tick-self.last_tick > 30_000_000:
      self.turn.response.reset()
    self.last_tick = tick
    state, cs = sm['controlsState'], sm['carState']
    t = {'reason':'disabled'}
    if self.turn_enabled:
      md = self.match('modelV2',state.lateralPlanMonoTime)
      if md is None:
        t = self.turn.reject({}, 'unaligned')
      else:
        r = observe_turn(self.turn,md,cs,state,state.lateralPlanMonoTime,tick,True)
        t = dict(reason=r['reason'], source=str(md.actionModelSource),
                 candidate=r.get('clipped_candidate') if r['eligible'] else None, baseline=state.desiredCurvature)
    if not (sm.valid['longitudinalPlan'] and sm.alive['longitudinalPlan'] and 0 < stamp <= now_ns
            and 0 <= now_ns-stamp <= 200_000_000 and stamp >= self.last_plan):
      self.last_plan=0
      self.coast.sample()
      self.c=self.d={'reason':'stale'}
    elif stamp != self.last_plan:
      plan = sm['longitudinalPlan']
      self.last_plan = stamp
      md = self.match('modelV2',plan.modelMonoTime)
      nav = self.match('carrotMan',plan.i5Trace.carrotMonoTime)
      if not 0 < plan.modelMonoTime <= stamp <= plan.modelMonoTime+200_000_000:
        self.coast.sample()
        self.c=self.d={'reason':'unaligned'}
      else:
        self.c = observe_curve(plan,stamp,md,nav)
        self.d = self.coast.observe_carrot(plan,stamp,self.dec_enabled)
    return dict(format='i5.observe.v2', tick=tick, plan=self.last_plan, turn=t, curve=self.c, dec=self.d)


def read_device(stop, queue, turn, dec):
  from openpilot.cereal import messaging, car
  from openpilot.common.params import Params
  from opendbc.car.hyundai.steering_observations import STATUS_KEY
  params = Params()
  runtime = None
  sm = messaging.SubMaster(list(SERVICES), poll='controlsState')
  reader = Reader(turn, dec)
  next_send = 0
  config = None
  cp = None
  while not stop.is_set():
    sm.update(100)
    now = time.monotonic_ns()
    data = reader.sample(sm,now)
    if not data or now < next_send:
      continue
    next_send = now + 200_000_000
    data['limits'] = {'reason':'unknown_config'}
    try:
      if not params.get_bool('LowSpeedSteerObserveOnly'):
        data['limits'] = {'reason':'disabled'}
      else:
        if runtime is None:
          runtime = Params('/dev/shm/params')
        blob = params.get('CarParams')
        if blob != config:
          cp = None
          reader.reset()
          cp = messaging.log_from_bytes(blob,car.CarParams) if blob else None
          config = blob
          continue
        data['limits'] = observe_snapshot(cp,runtime.get(STATUS_KEY),now*1e-9,True)
    except Exception:
      cp = config = None
    queue.append(data)
