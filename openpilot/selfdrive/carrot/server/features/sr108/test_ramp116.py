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
    self.assertEqual(pre.choose('s', 75., a, source='amap', native=40)['decision'], 'gap_over_20pct')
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
