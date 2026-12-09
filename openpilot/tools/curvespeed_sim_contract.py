"""Offline CurveSpeed V2 proposal/release contract, synthetic units only.

Not imported by runtime. No vehicle adapter, real speeds, timers or actuator IO.
The reference arbiter exercises an interface, not a calibrated driving policy.
"""
from dataclasses import dataclass
import math
import unittest


def valid(x):
  return type(x) in (float, int) and math.isfinite(x) and x >= 0


@dataclass(frozen=True)
class Frame:
  tick: int
  session: str
  baseline: float
  caps: tuple
  fresh: bool = True
  handover: bool = False
  release_verified: bool = False


class SyntheticArbiter:
  """Explicit withdrawal on missing evidence. All values are toy units."""
  def __init__(self):
    self.reset()

  def reset(self):
    self.previous = None
    self.last = None
    self.session = None

  def step(self, frame):
    if (type(frame.tick) is not int or frame.tick < 0 or
        type(frame.session) is not str or not frame.session.strip() or
        frame.fresh is not True or frame.handover is not False or
        type(frame.release_verified) is not bool or not valid(frame.baseline) or
        type(frame.caps) is not tuple or not frame.caps or
        not all(valid(x) for x in frame.caps)):
      self.reset()
      return None
    if self.last is not None and (frame.tick != self.last + 1 or frame.session != self.session):
      self.reset()
      return None
    bound = min(frame.baseline, *frame.caps)
    if self.previous is not None and not frame.release_verified:
      bound = min(bound, self.previous)
    self.previous, self.last, self.session = bound, frame.tick, frame.session
    return bound


def f(tick, caps=(5,), **kw):
  return Frame(tick, kw.pop('session', 'synthetic'), kw.pop('baseline', 10), caps, **kw)


class ContractTests(unittest.TestCase):
  def test_source_reordering(self):
    a = SyntheticArbiter()
    self.assertEqual([a.step(f(i, caps)) for i, caps in enumerate([(4, 7), (7, 4), (4, 7)])], [4, 4, 4])

  def test_withdrawal_and_release(self):
    a = SyntheticArbiter()
    self.assertEqual(a.step(f(0, (4, 7))), 4)
    self.assertEqual(a.step(f(1, (7,))), 4)
    self.assertEqual(a.step(f(2, (7,), release_verified=True)), 7)

  def test_more_restrictive_proposal(self):
    a = SyntheticArbiter()
    self.assertEqual(a.step(f(0, (8,))), 8)
    self.assertEqual(a.step(f(1, (3,))), 3)

  def test_baseline_bound(self):
    a = SyntheticArbiter()
    self.assertEqual(a.step(f(0, (8,), baseline=2)), 2)

  def test_handover(self):
    a = SyntheticArbiter()
    a.step(f(0))
    self.assertIsNone(a.step(f(1, handover=True)))
    self.assertEqual(a.step(f(2, (8,))), 8)

  def test_stale(self):
    a = SyntheticArbiter()
    a.step(f(0))
    self.assertIsNone(a.step(f(1, fresh=False)))
    self.assertEqual(a.step(f(2, (8,))), 8)

  def test_invalid_caps(self):
    for caps in ((), (float('nan'),), (float('inf'),), (-1,), (True,), [5]):
      with self.subTest(caps=caps):
        self.assertIsNone(SyntheticArbiter().step(f(0, caps)))

  def test_invalid_baseline(self):
    for baseline in (None, True, float('inf'), -1):
      self.assertIsNone(SyntheticArbiter().step(f(0, baseline=baseline)))

  def test_duplicate_and_gap(self):
    for tick in (0, 2, -1):
      a = SyntheticArbiter()
      a.step(f(0))
      self.assertIsNone(a.step(f(tick)))

  def test_session_change(self):
    a = SyntheticArbiter()
    a.step(f(0))
    self.assertIsNone(a.step(f(1, session='different')))
    self.assertEqual(a.step(f(2, (8,), session='different')), 8)

  def test_invalid_release(self):
    self.assertIsNone(SyntheticArbiter().step(f(0, release_verified=1)))

  def test_bounds_exhaustive(self):
    for prior in range(11):
      for base in range(11):
        for cap in range(11):
          for release in (False, True):
            a = SyntheticArbiter()
            a.step(f(0, (prior,)))
            result = a.step(f(1, (cap,), baseline=base, release_verified=release))
            self.assertLessEqual(result, min(base, cap))
            if not release:
              self.assertLessEqual(result, prior)


if __name__ == '__main__':
  unittest.main(verbosity=2)
