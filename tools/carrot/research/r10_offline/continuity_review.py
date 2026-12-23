"""Read-only historical continuity comparison. Never calculates actuator commands.

A is the recorded immediate target. B is the already-recorded MPC trajectory's
first velocity, used as a reference ONLY when the old scene-curve branch can
be attributed by three timestamp choices. Other entries are labeled negative
controls, not simulated closed-loop regressions. No device or network access.
"""
import bisect
import collections
import importlib.util
import math
import pathlib
from types import SimpleNamespace


def residual(v0, v1, a0, a1, dt):
    if not all(math.isfinite(v) for v in (v0, v1, a0, a1, dt)) or not 0 < dt <= .15:
        return None
    return 3.6 * (v1 - v0 - (a0 + a1) * dt / 2)


def attributed(row, trials):
    # Evidence match only: not a controller condition or safety threshold.
    return (row['src'] == 'e2e' and not row['lead'] and not row['stop'] and not row['fcw']
            and math.isfinite(row['v0']) and row['v0'] >= 0 and len(trials) == 3
            and all(t is not None and t['clear'] and t['wins']
                    and abs(t['a'] - row['a']) <= 1e-4
                    and abs(t['v'] - row['v']) * 3.6 <= .10 for t in trials))


def reference(row, trials):
    """Select a recorded value for an offline comparison; never a command."""
    return row['v0'] if attributed(row, trials) else row['v']


def load_curve(path):
    spec = importlib.util.spec_from_file_location('r10_original_curve', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.CurveSpeed


def read_log(path, schema, curve):
    import zstandard
    D = collections.defaultdict(list)
    cp = None
    with pathlib.Path(path).open('rb') as f, zstandard.ZstdDecompressor().stream_reader(f) as rd:
        data = rd.read()
    selected = {'modelV2', 'carState', 'controlsState', 'selfdriveState', 'longitudinalPlan', 'liveParameters', 'carControl'}
    for evt in schema.Event.read_multiple_bytes(data):
        k = evt.which()
        t = int(evt.logMonoTime)
        if k == 'carParams':
            cp = bool(evt.carParams.openpilotLongitudinalControl)
            continue
        if k not in selected:
            continue
        e = getattr(evt, k)
        if k == 'modelV2':
            v = dict(times=list(e.position.t), speeds=list(e.velocity.x), yaw=list(e.orientationRate.z), a=float(e.action.desiredAcceleration))
        elif k == 'carState':
            v = dict(ego=float(e.vEgo), ratio=float(e.vCluRatio), brake=bool(e.brakePressed), gas=bool(e.gasPressed))
        elif k == 'carControl':
            v = dict(active=bool(e.longActive))
        elif k == 'controlsState':
            v = dict(off=str(e.longControlState) == 'off', force=bool(e.forceDecel))
        elif k == 'selfdriveState':
            v = dict(enabled=bool(e.enabled))
        elif k == 'liveParameters':
            v = dict(roll=float(e.roll))
        else:
            v = dict(model=int(e.modelMonoTime), src=str(e.longitudinalPlanSource), a=float(e.aTarget), base=float(e.aTargetBase),
                     v=float(e.vTargetNow), cruise=float(e.cruiseTarget), v0=float(e.speeds[0]) if len(e.speeds) else float('nan'),
                     lead=bool(e.hasLead), stop=bool(e.shouldStop), fcw=bool(e.fcw), planner_seconds=float(e.plannerExecutionTime))
        D[k].append((t, bool(evt.valid), v))
    for arr in D.values():
        arr.sort(key=lambda q:q[0])
    ts = {k:[q[0] for q in arr] for k,arr in D.items()}
    models = {t:(valid,v) for t,valid,v in D['modelV2']}
    keys = ('carState', 'controlsState', 'selfdriveState', 'liveParameters', 'carControl')
    def latest(k,t):
        i = bisect.bisect_right(ts.get(k,[]),t)-1
        return D[k][i] if i>=0 else None
    three = [curve(.05) for _ in range(3)]
    result=[]
    for t, valid, p in D['longitudinalPlan']:
        if not valid:
            for c in three: c.reset()
            result.append(None)
            continue
        if not all(math.isfinite(p[w]) for w in ('a','v','v0','base','cruise','planner_seconds')):
            for c in three: c.reset()
            result.append(None)
            continue
        row=dict(p,t=t,matched=False,manual=False,active=False,curve_proxy=None,ambiguity=False)
        trial=[]
        model_pair=models.get(p['model'])
        if model_pair is None:
            for c in three: c.reset()
            row.update(ref=p['v'],ambiguity=True)
            result.append(row)
            continue
        ok,m=model_pair
        model=SimpleNamespace(position=SimpleNamespace(t=m['times']),velocity=SimpleNamespace(x=m['speeds']),orientationRate=SimpleNamespace(z=m['yaw']))
        lat=[abs(s*y) for mt,s,y in zip(m['times'],m['speeds'],m['yaw']) if 0<=mt<4 and math.isfinite(s*y)]
        row['curve_proxy']=max(lat) if lat else None
        for c,rt in zip(three,(t-int(p['planner_seconds']*1e9),p['model'],t)):
            q=[latest(k,rt) for k in keys]
            if any(x is None for x in q):
                c.reset(); trial.append(None); continue
            cs,ctl,sd,lp,cc=[x[2] for x in q]
            manual=cs['gas'] or cs['brake']
            row['manual']|=manual; row['active']|=cc['active']
            enabled=bool(cp and ok and all(x[1] for x in q) and not ctl['off'] and not ctl['force']
                         and cc['active'] and sd['enabled'] and cs['ego']>=3 and not manual)
            # Reproduce the historical branch, not a proposed real-time output.
            offset=c.update(model,lp['roll'] if enabled else 0.,p['model'],t,enabled)
            a=m['a']+offset
            ceiling=p['cruise']/3.6*(cs['ratio'] if cs['ratio']>.5 else 1.)
            v=min(p['v0'],ceiling,max(0.,cs['ego']+a*.05))
            clear=enabled and all(0<=rt-x[0]<=150_000_000 for x in q) and 0<t-p['model']<=200_000_000
            trial.append(dict(a=a,v=v,wins=offset<0 and a<p['base'],clear=clear))
        row['ambiguity']=any(x is None for x in trial)
        row['matched']=attributed(row,trial)
        row['ref']=reference(row,trial)
        row['single_trial_wins']=sum(x is not None and x['wins'] for x in trial)
        result.append(row)
    return result


def review(path, schema, curve):
    rows=read_log(path,schema,curve)
    counts=collections.Counter(); cat=collections.defaultdict(lambda:{'pairs':0,'flag_a':0,'flag_b':0,'max_a':0.,'max_b':0.})
    transitions=[]; srcs=collections.Counter(); ref_windows=[]
    t0=next((r['t'] for r in rows if r is not None),0)
    for r in rows:
        if r is None: counts['invalid_or_nonfinite']+=1; continue
        counts['valid']+=1; srcs[r['src']]+=1
        counts['matched']+=r['matched']; counts['manual']+=r['manual']; counts['lead']+=r['lead']; counts['stop']+=r['stop']; counts['fcw']+=r['fcw']
        counts['ambiguous']+=r['ambiguity']; counts['active']+=r['active']
        counts['curve_proxy_high']+=r['curve_proxy'] is not None and r['curve_proxy']>=1
        counts['e2e_other']+=r['src']=='e2e' and not r['matched']
        counts['lead_stop_manual_matched']+=r['matched'] and (r['lead'] or r['stop'] or r['fcw'] or r['manual'])
        if r['matched']: ref_windows.append(abs(r['v0']-r['v'])*3.6)
    for a,b in zip(rows,rows[1:]):
        if a is None or b is None:counts['pairs_unavailable']+=1;continue
        dt=(b['t']-a['t'])/1e9
        x=residual(a['v'],b['v'],a['a'],b['a'],dt)
        y=residual(a['ref'],b['ref'],a['a'],b['a'],dt)
        if x is None or y is None:counts['pairs_unavailable']+=1;continue
        labels=['all']
        if a['stop'] or b['stop']:labels.append('planned_stop')
        if a['manual'] or b['manual']:labels.append('manual')
        if a['lead'] or b['lead']:labels.append('follow')
        if a['fcw'] or b['fcw']:labels.append('fcw')
        if a['curve_proxy'] is not None and b['curve_proxy'] is not None:
            ca=a['curve_proxy']>=1; cb=b['curve_proxy']>=1
            if ca or cb:labels.append('curve_proxy')
            if not ca and cb:labels.append('curve_entry_proxy')
            if ca and not cb:labels.append('curve_exit_proxy')
        if a['src']==b['src']=='cruise' and not (a['lead'] or b['lead'] or a['stop'] or b['stop'] or a['manual'] or b['manual']):labels.append('unprotected_cruise')
        if a['matched'] or b['matched']:labels.append('attributed_curve_reference')
        if a['src']!=b['src']:
            labels.append('source_switch')
            if a['matched'] or b['matched']:
                transitions.append(dict(seconds=round((b['t']-t0)/1e9,3),from_source=a['src'],to_source=b['src'],a_residual_kph=x,b_residual_kph=y))
        for label in labels:
            c=cat[label]; c['pairs']+=1; c['flag_a']+=abs(x)>1; c['flag_b']+=abs(y)>1
            c['max_a']=max(c['max_a'],abs(x)); c['max_b']=max(c['max_b'],abs(y))
    return dict(counts=dict(counts),sources=dict(srcs),categories=dict(cat),transitions=transitions,
                reference_delta=dict(n=len(ref_windows),min=min(ref_windows,default=0),max=max(ref_windows,default=0)))

