from pathlib import Path
import tempfile
from types import SimpleNamespace as NS
import unittest

from .ramp116 import CrossCheck, ExitReview, candidate, limits, preview, project, resolve

CONFIG = dict(AutoTurnControl=2, AutoNaviSpeedDecelRate=120, AutoTurnControlTurnEnd=3, AutoCurveSpeedLowerLimit=30)


def plan():
  path = [[121., 24.+i*.0009] for i in range(10)]
  steps = [dict(at=i, type=t, modifier=direction, road='測試交流道', seconds=5.)
           for i, t, direction in [(0, 'depart', ''), (5, 'off ramp', 'slight right'), (7, 'fork', 'slight right'), (9, 'arrive', '')]]
  return dict(path=path, steps=steps, profile=[[0, 110, 'motorway', 'road'], [5, 50, 'secondary', 'ramp']])


class RampReviewTest(unittest.TestCase):
  def test_fork_is_not_entry(self):
    r = plan()
    result = candidate(r, '測試交流道', 'right', 700)
    self.assertAlmostEqual(result['offset'], 200, delta=1)
    self.assertEqual(result['limit'], 50)
    self.assertEqual(candidate(r, '測試交流道', 'right', 500)['offset'], 0)
    self.assertIsNone(candidate(r, '測試交流道', 'right', 610))
    self.assertIsNone(candidate(r, '其他交流道', 'right', 700))
    self.assertIsNone(candidate(r, '測試交流道', 'left', 700))
    r['steps'][2]['modifier'] = 'slight left'
    self.assertIsNone(candidate(r, '測試交流道', 'right', 700))

  def test_no_inheritance_from_next_road_or_other_branch(self):
    r = plan()
    for limit, use in [(None, 'ramp'), (110, 'ramp'), (50, 'road'), (0, 'ramp')]:
      r['profile'][1] = [5, limit, 'secondary', use]
      self.assertIsNone(limits(r, r['steps'][1]))
    a = candidate(plan(), '測試交流道', 'right', 700)
    self.assertIsNone(resolve([]))
    self.assertIsNone(resolve([a, dict(a, limit=40)]))
    self.assertIsNone(resolve([a, dict(a, offset=0)]))
    self.assertIsNone(resolve([a, dict(a, path=[[121., 24.]])]))
    self.assertIsNone(resolve([dict(a, curves=[(100,80,50)]), dict(a, curves=[(97,160,69)])]))

  def test_curve_uses_apex_not_entry(self):
    early = preview(750, 110, 90, [(60, 55, 40)], CONFIG, 105)
    self.assertFalse(early['lower'])
    self.assertIsNone(early['curveM'])
    late = preview(120, 110, 90, [(60, 55, 40)], CONFIG, 90)
    self.assertEqual((late['basis'], late['curveM'], late['curveKph']), ('curve', 180, 40))
    self.assertTrue(40 < late['cap'] < 90)
    self.assertEqual(preview(120, 110, 50, [(60, 190, 70)], CONFIG, 90)['basis'], 'limit')

  def test_instant_gap_is_only_a_diagnostic(self):
    a = preview(173, 110, 50, [], CONFIG, 75.8)
    self.assertTrue(a['lower'])
    self.assertFalse(a['wideGap'])
    self.assertTrue(preview(99, 110, 50, [], CONFIG, 74.2)['wideGap'])
    for d in (0, -1, 801, float('nan')):
      self.assertIsNone(preview(d, 110, 50, [], CONFIG, 105))
    for key, invalid in [('AutoTurnControl', 0), ('AutoNaviSpeedDecelRate', 0), ('AutoTurnControlTurnEnd', 16)]:
      self.assertIsNone(preview(150, 110, 50, [], {**CONFIG,key:invalid}, 90))

  def test_fix_freshness_angle_and_anchor(self):
    c = CrossCheck()
    item = candidate(plan(), '測試交流道', 'right', 700)
    def hit(step, **kwargs):
      x = dict(result=item, fix=[121.,24+step*2/110900,0], stamp=1+step*.1, now=1+step*.1,
               accuracy=3, reported=700, config=CONFIG, speed=72)
      return c.update(**{**x,**kwargs})
    for _ in range(4):
      self.assertIsNone(hit(0))
    self.assertIsNone(hit(1))
    self.assertIsNotNone(hit(2))
    self.assertIsNone(hit(3, reported=500))
    self.assertIsNone(hit(4, accuracy=6))
    self.assertIsNone(hit(5, now=4))
    self.assertIsNone(hit(6, fix=[121., 24., 180]))
    self.assertIsNone(hit(7, fix=[121.01, 24., 0]))
    self.assertIsNone(project([], [121.,24.,0]))

  def test_expired_answer_cannot_cross_sessions_or_map_update(self):
    with tempfile.TemporaryDirectory() as root:
      review = ExitReview(root)
      path = Path(root)/'taiwan.tar'
      path.touch()
      review.retry = 100.
      review.mailbox = (review.epoch, {'unusable':True})
      evidence = NS(last=NS(key=('new', 3000, 101, '測試交流道'), received=1e9), distance=700, reason='not_lower')
      gps = dict(longitude=121.,latitude=24.,bearingDeg=0.,horizontalAccuracy=2.,bearingAccuracyDeg=1.,speed=25.)
      car = NS(canValid=True,canTimeout=False,gearShifter='drive',vEgo=25.)
      def sample():
        return review.sample(evidence, (1., gps), car, 1.1, CONFIG)
      self.assertIsNone(sample())
      self.assertIsNone(review.geometry)
      review.geometry = candidate(plan(), '測試交流道', 'right', 700)
      evidence.reason = 'proposal'
      self.assertIsNone(sample())
      other = Path(root)/'update'
      other.touch()
      other.replace(path)
      self.assertIsNone(sample())
      self.assertIsNone(review.geometry)
      car.gearShifter = 'park'
      self.assertIsNone(sample())
      self.assertIsNone(review.key)


class PreSelectionTest(unittest.TestCase):
  def test_official_apex_constrains_fork(self):
    from openpilot.selfdrive.carrot.ramp_speed import calculate_current_speed, curve_speed_for_radius
    curve = curve_speed_for_radius(55)
    a = preview(170, 110, 80, [(60, 55, curve)], CONFIG, 100)
    expected = calculate_current_speed(60, curve, 3., 1.2)
    self.assertEqual(a['forkKph'], round(expected, 1))
    self.assertEqual(a['basis'], 'curve')
    self.assertLess(a['cap'], preview(170, 110, 80, [], CONFIG, 100)['cap'])
    self.assertIsNone(preview(170, 110, 80, [], dict(CONFIG, AutoNaviSpeedCtrlMode=0), 100))

  def test_pre_source_and_session(self):
    from openpilot.selfdrive.carrot.ramp_pre import RampPre
    pre = RampPre()
    a = preview(149, 110, 50, [], CONFIG, 75.)
    self.assertEqual(pre.choose('s', 75., a, source='amap', native=70)['preKph'], 70)
    self.assertEqual(pre.choose('s', 75., a, source='amap')['preKph'], 70.5)
    self.assertIsNone(pre.choose('s', 75., a, source='offline', native=70))
    self.assertIsNone(pre.choose('s', 75., None, source='amap'))
    self.assertEqual(pre.choose('s', 75., a, source='amap', native=40)['decision'], 'gap_over_limit')
    self.assertEqual(pre.choose('s', 75., a, source='amap')['decision'], 'session_latched')
    self.assertEqual(pre.choose('next', 75., a, source='offline')['preKph'], 70.5)

  def test_no_exit_no_pre_even_with_adjacent_lower_limit(self):
    from .shadow116 import Shadow116
    from .live import Fix
    r = plan()
    fix = Fix(r['path'][3], 5., 3., 0., 25.)
    for kind in ('continue', 'fork', 'merge', 'turn'):
      r['steps'][1]['type'] = kind
      o = Shadow116(r, 1).evaluate(3, 0, fix, 5., CONFIG)
      self.assertIsNone(o['pre'])
      self.assertNotIn('rampPreview', o)
    r['steps'][1]['type'] = 'off ramp'
    shadow = Shadow116(r, 2)
    self.assertIn('rampPreview', shadow.evaluate(3, 0, fix, 5., CONFIG))
    self.assertNotIn('rampPreview', shadow.evaluate(3, 0, fix, 6., CONFIG))
    parked = NS(vEgo=25., canValid=True, canTimeout=False, gearShifter='park')
    self.assertNotIn('rampPreview', shadow.evaluate(3, 0, fix, 5., CONFIG, car=parked))

  def test_review_exit_prefers_current_and_never_promotes_next_over_straight(self):
    from openpilot.selfdrive.carrot.tests.test_exit_pre import push, sample
    from .ramp116 import RampExitEvidence
    from copy import deepcopy
    for current, reason in ((101, 'proposal'), (51, 'no_exit'), (1003, 'no_exit')):
      seen = RampExitEvidence()
      for i in range(3):
        sm = sample(i)
        msg = sm['carrotNavi']
        msg.guidanceCurrent = deepcopy(msg.guidanceNext)
        msg.guidanceCurrent.turnType = current
        push(seen, sm)
      self.assertEqual(seen.reason, reason)

  def test_review_absent_vs_expired_policy(self):
    from openpilot.selfdrive.carrot.tests.test_exit_pre import push, sample
    from .ramp116 import RampExitEvidence
    seen = RampExitEvidence()
    for i in range(3):
      sm = sample(i)
      item = sm['carrotNavi'].speed
      item.preAdjustValid, item.preAdjustKph, item.preAdjustDeadlineMonoTimeNanos = False, 0, 0
      push(seen, sm)
    self.assertEqual(seen.reason, 'map_only')
    sm = sample(3)
    sm['carrotNavi'].speed.preAdjustDeadlineMonoTimeNanos = 1
    push(seen, sm)
    self.assertEqual(seen.reason, 'no_policy')
    sm = sample(4)
    item = sm['carrotNavi'].speed
    item.preAdjustValid, item.preAdjustKph, item.preAdjustDeadlineMonoTimeNanos = False, 0, 0
    push(seen, sm)
    self.assertEqual(seen.reason, 'no_policy')


class RampWindowTest(unittest.TestCase):
  def setUp(self):
    from openpilot.selfdrive.carrot.ramp_pre import RampPre
    self.pre = RampPre()

  def sample(self, stamp=10., remaining=2000, distance=100, lon=121., cap=79.9,
             route=3000, source='amap', native=None):
    from openpilot.selfdrive.carrot.ramp_pre import ExitFix
    match = ExitFix((source, route), stamp, remaining, (lon, 24.), distance)
    return self.pre.choose('session', 100., dict(entryM=distance, cap=cap, lower=True),
                           source=source, native=native, fix=match)

  def later(self, i, **kwargs):
    return self.sample(**dict(dict(stamp=40.+i*.5, remaining=1400-i*14, distance=200-i*14,
                                   lon=121.006, cap=84.), **kwargs))

  def test_only_confirmed_later_exit_can_recover(self):
    for source in ('offline', 'amap'):
      self.setUp()
      self.assertEqual(self.sample(source=source)['decision'], 'gap_over_limit')
      first = self.later(0, source=source)
      self.assertEqual(first['decision'], 'checking_exit')
      self.assertIsNone(first['preKph'])
      self.assertTrue(first['wideGap'])
      self.assertNotIn('nose', first)
      for _ in range(4):
        self.assertIsNone(self.later(0, source=source)['preKph'])
      self.assertIsNone(self.later(1, source=source)['preKph'])
      self.assertEqual(self.later(2, source=source, cap=83.)['preKph'], 83.)
      self.assertIsNone(self.sample(stamp=42., source=source, cap=90.))

  def test_no_unlock_by_relabel_time_or_missing_evidence(self):
    self.sample()
    for overrides in [dict(lon=121.00005), dict(remaining=1900), dict(route=3001), dict(stamp=11.),
                      dict(source='offline'), dict(stamp=8.), dict(remaining=1830, distance=45)]:
      self.assertEqual(self.later(0, **overrides)['decision'], 'exit_latched')
    self.assertIsNone(self.later(0, lon=float('nan')))
    self.assertIsNone(self.later(0, remaining=1))
    self.later(0)
    self.later(1)
    self.assertIsNone(self.pre.choose('session', 100., None, source='amap'))
    self.assertIsNone(self.later(2)['preKph'])
    self.assertIsNone(self.later(3, distance=40)['preKph'])
    self.assertIsNone(self.later(4)['preKph'])

  def test_guard_rechecks_native_at_new_exit(self):
    self.pre.bind(17)
    self.sample()
    self.later(0)
    self.later(1)
    self.assertEqual(self.later(2, native=82.99)['decision'], 'gap_over_limit')
    self.assertIsNone(self.later(3, native=85.)['preKph'])

  def test_window_ceiling_and_priority(self):
    def calc(m, **config):
      return preview(m, 110, 50, [], dict(CONFIG, **config), 90.)
    s = dict(SR116RampLead=2, SR116RampSpeed=0)
    self.assertEqual(calc(250), calc(250, SR116RampLead=0))
    self.assertEqual(calc(250, **s), calc(250, SR116RampLead=2, SR116RampSpeed=80))
    self.assertEqual(calc(100, SR116RampSpeed=40)['forkKph'], 40)
    self.assertEqual(calc(100, **s), calc(100))
    self.assertIsNone(preview(200, 110, 0, [], dict(CONFIG, SR116RampSpeed=40), 90.))
    for bad in [dict(SR116RampLead=-1), dict(SR116RampLead=4), dict(SR116RampSpeed=45), dict(SR116RampSpeed=130)]:
      self.assertIsNone(calc(200, **bad))
    cases = [calc(m, **s) for m in range(800, 0, -1)]
    old = [calc(m) for m in range(800, 0, -1)]
    self.assertGreater(next(r['entryM'] for r in cases if r['lower']), next(r['entryM'] for r in old if r['lower']))
    self.assertTrue(all(50 <= a['cap'] <= b['cap'] for a, b in zip(cases, old, strict=True)))
    acted = [min(90., q['cap']) for q in cases]
    self.assertTrue(all(0 <= l-r < .5 for l, r in zip(acted, acted[1:])))
    self.assertEqual(self.pre.choose('s', 90., calc(220, **s), source='amap', native=82.)['preKph'], 82.)

  def test_gap_cannot_be_rounded_away(self):
    a = dict(entryM=100, cap=80., rawKph=79.999, lower=True)
    result = self.pre.choose('s', 100., a, source='offline')
    self.assertEqual(result['decision'], 'gap_over_limit')
    self.assertNotIn('rawKph', result)
    self.assertIsNone(result['preKph'])

  def test_preview_gap_matches_selected_limit_for_both_sources(self):
    from openpilot.selfdrive.carrot.ramp_pre import RampPre
    from .live import Fix
    from .shadow116 import Shadow116
    r = plan()
    fix = Fix(r['path'][3], 5., 3., 0., 100./3.6)
    for percent, reject in [(10, True), (17, True), (20, False)]:
      config = dict(CONFIG, PreSpeedGapPercent=percent)
      a = preview(200, 110, 50, [], config, 100.)
      self.assertEqual(a['wideGap'], reject)
      pre = RampPre(percent=percent)
      amap = pre.choose('s', 100., a, source='amap', native=82.)
      self.assertEqual(amap['wideGap'], reject)
      shadow = Shadow116(r, 1)
      offline = shadow.evaluate(3, 0, fix, 5., config)['rampPreview']
      self.assertEqual(offline['wideGap'], reject)
      self.assertEqual(offline['decision'], 'gap_over_limit' if reject else 'lower')
      self.assertEqual(shadow.pre.bind(20), percent)
      self.assertEqual(shadow.pre.guard.blocked, reject)

  def test_active_gap_is_fresh_and_frozen(self):
    from unittest.mock import patch
    from .ramp116 import _active_gap, read_config
    class SM(dict):
      pass
    diag = NS(v=1, limitBp=1700)
    sm = SM(carrotMan=NS(preDiag=diag))
    sm.alive = sm.valid = {'carrotMan': True}
    sm.logMonoTime = {'carrotMan': 1_000_000_000}
    self.assertEqual(_active_gap(sm, 1.1), 17)
    for invalid in (950, 1001, 2050, True, None):
      diag.limitBp = invalid
      self.assertIsNone(_active_gap(sm, 1.1))
    diag.limitBp = 1700
    self.assertIsNone(_active_gap(sm, 1.4))
    params = NS(get_int=lambda k: 0, get=lambda k, return_default: 0)
    with patch(__package__+'.ramp116.time.monotonic', return_value=1.1):
      self.assertEqual(read_config(params, review=self.pre, sm=sm)['PreSpeedGapPercent'], 17)
      self.assertEqual(self.sample(cap=82.)['decision'], 'gap_over_limit')
      diag.limitBp = 2000
      self.assertEqual(read_config(params, review=self.pre, sm=sm)['PreSpeedGapPercent'], 17)
      self.assertIsNone(self.sample(cap=90.)['preKph'])

  def test_absent_values_and_explicit_zero(self):
    from .ramp116 import read_config
    values = {}
    defaults = dict(SR116RampLead=2, SR116RampSpeed=0, PreSpeedGapPercent=20)
    params = NS(get_int=lambda k: CONFIG.get(k, 0),
                get=lambda k, return_default=False: values.get(k, defaults[k] if return_default else None))
    self.assertEqual(read_config(params)['PreSpeedGapPercent'], 20)
    values['PreSpeedGapPercent'] = 14
    self.assertEqual(read_config(params, review=self.pre)['PreSpeedGapPercent'], 14)
    values['PreSpeedGapPercent'] = 20
    self.assertEqual(read_config(params, review=self.pre)['PreSpeedGapPercent'], 14)
    self.assertEqual(read_config(params)['SR116RampLead'], 2)
    values.update(SR116RampLead=0, SR116RampSpeed=40)
    offline = read_config(params, ('MapTurnSpeedFactor',))
    self.assertEqual(read_config(params)['SR116RampLead'], 0)
    self.assertEqual(offline['SR116RampSpeed'], 40)
    self.assertIn('MapTurnSpeedFactor', offline)
