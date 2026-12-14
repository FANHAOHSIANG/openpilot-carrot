"""Audit B's existing envelope on copies. Never feed a new cap into the planner."""
from math import isfinite
from openpilot.selfdrive.controls.lib.hkg_phase1 import CurveSpeedEnvelope, curve_speed_target


def number(v):
  return type(v) in (float, int) and isfinite(v)


class CurveAudit:
  def __init__(self):
    self.env = CurveSpeedEnvelope()
    self.last = None

  def sample(self, model, cs, *, mono, cruise, carrot, active, hkg, fresh, reset, forced, mode,
             pre=None, vturn=None, lead=None, stop=None, source=None, final=None, dt=.05):
    """All speeds m/s, source and final from a synchronized planner trace only.
    pre/vturn are contextual values. Lead and stop are constraints, not extra speed caps.
    """
    event = dict(mono_s=mono if number(mono) else None, cruise=cruise, carrot=carrot, pre=pre, vturn=vturn,
                 lead=lead if type(lead) is bool else None, stop=stop if type(stop) is bool else None,
                 source=source if source in ('lead0','lead1','lead2','cruise','e2e','stop') else None,
                 final=final, target=None, ceiling=None, acc_reference=None, status='inactive', reason=None)
    for key in ('cruise', 'carrot', 'pre', 'vturn', 'final'):
      if not number(event[key]) or event[key] < 0:
        event[key] = None
    def reset_event(reason):
      self.env.reset()
      self.last = None
      return dict(event, reason=reason)

    if not hkg:
      return reset_event('disabled')
    if reset or forced or mode != 'acc' or not active:
      return reset_event('forced' if forced else 'reset' if reset else 'not_active_acc')
    if (not fresh or not number(mono) or mono <= 0 or not number(dt) or not 0 < dt <= .1 or
        self.last is not None and not 0 < mono - self.last <= .100001):
      return reset_event('clock_or_freshness')
    if event['cruise'] is None or event['carrot'] is None or cruise <= 0:
      return reset_event('missing_cruise')
    self.last = mono
    try:
      if not number(cs.vEgo):
        return reset_event('speed')
      target = curve_speed_target(model, cs.vEgo)
      if target is None:
        return reset_event('invalid_model')
      event['target'] = target if isfinite(target) else None
      value = self.env.update(cs, model, cruise, enabled=True, fresh=True, active=True, dt=dt)
    except (AttributeError, TypeError, ArithmeticError, IndexError, ValueError):
      return reset_event('invalid_model')
    event.update(reason=self.env.reason, acc_reference=carrot)
    if value >= cruise:
      return event
    event.update(ceiling=value, acc_reference=min(carrot, value), status='unverified')
    if carrot < value or event['stop'] or event['source'] in ('lead0','lead1','lead2','stop'):
      event['status'] = 'other_constraint'
    elif abs(carrot - value) <= 1e-6:
      event['status'] = 'tie'
    elif event['source'] == 'cruise' and event['stop'] is False and event['final'] is not None:
      if abs(final - value) < 1e-5:
        event['status'] = 'binding'
      elif final < value:
        event['status'] = 'other_constraint'
    return event

def observe_curve(plan, stamp_ns, model=None, nav=None):
  """Reported planner values, separately from reconstructed references. No raw nav text leaves here."""
  import re
  trace = plan.i5Trace
  if not trace.valid or not trace.modelValid:
    return {'reason': 'no_trace'}
  if any(not number(v) or not 0 <= v <= 100 for v in (trace.cruise, trace.carrot, trace.ceiling, trace.speed)):
    return {'reason': 'invalid'}
  source = str(plan.longitudinalPlanSource)
  if source not in ('lead0','lead1','lead2','cruise','e2e'):
    return {'reason':'invalid'}
  reason = str(trace.reason)
  if reason not in ('curve','release','inactive','disabled','repeated_model','qualifying','straight','invalid_model'):
    reason = 'unknown'
  if trace.reset or trace.forced or not trace.engaged or not trace.accMode or not trace.hkg:
    reason = ('reset' if trace.reset else 'forced' if trace.forced else 'disabled' if not trace.hkg else 'not_active_acc')
  cap = trace.ceiling if trace.ceiling > 0 and reason in ('curve','release') else None
  status = 'inactive'
  if cap is not None:
    if trace.carrot < cap or plan.shouldStop or source != 'cruise':
      status = 'other_constraint'
    elif trace.carrot == cap:
      status = 'tie'
    else:
      status = 'lower_reference'
  target = None
  if model is not None and trace.hkg:
    target = curve_speed_target(model, trace.speed)
    target = float(target) if target is not None and isfinite(target) else None
  nav_source = pre = vturn = nav_speed = None
  if nav is not None and 0 < trace.carrotMonoTime <= stamp_ns <= trace.carrotMonoTime + 250_000_000:
    name = str(nav.desiredSource).lower()
    nav_source = name if name in ('pre','vturn','route','atc','atc2','road','cam','section','hda_curve','gas','model') else 'other'
    vturn = abs(nav.vTurnSpeed) if 0 < abs(nav.vTurnSpeed) < 250 else None
    nav_speed = nav.desiredSpeed if 0 < nav.desiredSpeed <= 250 else None
    match = re.search(r'(?:^|\s)pre_raw=(\d{1,3}(?:\.\d+)?)(?=\s|$)',nav.szPosRoadName[:8192])
    if match and 0 < float(match[1]) < 250:
      pre = float(match[1])
  return dict(reason=reason, status=status, cruise=trace.cruise, carrot=trace.carrot, ceiling=cap, target=target,
              reference=min(cap,trace.carrot) if cap else None, source=source, stop=bool(plan.shouldStop),
              lead=bool(plan.hasLead), target_now=plan.vTargetNow if number(plan.vTargetNow) else None,
              nav=nav_source, nav_kph=nav_speed, pre_raw_kph=pre, vturn_kph=vturn)
