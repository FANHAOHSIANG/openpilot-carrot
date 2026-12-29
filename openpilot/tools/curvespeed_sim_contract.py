"""Offline CurveSpeed V2 proposal/release contract, synthetic units only.

Not imported by runtime. No vehicle adapter, real speeds, timers or actuator IO.
The reference arbiter exercises an interface, not a calibrated driving policy.
"""
from dataclasses import dataclass
import math
import unittest


def valid(x):
  if type(x) not in (float, int):
    return False
  try:
    return math.isfinite(x) and x >= 0
  except OverflowError:
    return False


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
    if (type(frame) is not Frame or type(frame.tick) is not int or frame.tick < 0 or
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


def synthetic_trace_report():
  """Fixed toy traces; measure discontinuities, not physical acceleration.

  The instantaneous reference ignores proposal history. Missing output is not
  a numeric zero or a proven runtime fallback. Cross-gap differences are
  reported separately and never counted as adjacent-frame changes.
  """
  cases = {
    'alternating': [f(i, (4 if i % 2 == 0 else 7,), release_verified=i == 5) for i in range(6)],
    'hold_without_release': [f(0, (2,))] + [f(i, (8,)) for i in range(1, 21)],
    'stale_reacquisition': [f(0, (4,)), f(1, (7,), fresh=False), f(2, (8,))],
    'handover_reacquisition': [f(0, (4,)), f(1, (7,), handover=True), f(2, (8,))],
    'session_reacquisition': [f(0, (4,)), f(1, (7,), session='new'), f(2, (8,), session='new')],
  }
  report = {}
  for name, frames in cases.items():
    a = SyntheticArbiter()
    proposal = [a.step(frame) for frame in frames]
    reference = [min(frame.baseline, *frame.caps) if frame.fresh and not frame.handover else None
                 for frame in frames]
    paired = [(r, p) for r, p in zip(reference, proposal) if r is not None and p is not None]
    adjacent = [i for i in range(1, len(frames))
                if all(v is not None for v in (reference[i-1], reference[i], proposal[i-1], proposal[i]))]
    valid_indices = [i for i, p in enumerate(proposal) if p is not None]
    report[name] = {
      'reference': reference, 'proposal': proposal,
      'paired_frames': len(paired), 'adjacent_pairs': len(adjacent),
      'reference_changes': sum(reference[i] != reference[i-1] for i in adjacent),
      'proposal_changes': sum(proposal[i] != proposal[i-1] for i in adjacent),
      'hold_deficit_frame_units': sum(r-p for r, p in paired),
      'withdrawn_frames': proposal.count(None),
      'cross_gap_deltas': [proposal[j]-proposal[i] for i, j in zip(valid_indices, valid_indices[1:]) if j > i+1],
    }
  return report


def release_label_report():
  """Falsify the assumed release flag against independent stipulated toy labels.

  The labels are not derived from the flag or the proposal. No time, speed,
  physical safety claim, road mapping, or actual fallback is modeled.
  """
  scenarios = {
    'correct_release': ([False, True, True, True], [False, True, True, True]),
    'early_release': ([False, False, False, True], [False, True, True, True]),
    'missed_release': ([False, True, True, True], [False, False, False, False]),
    'unknown_label': ([False, None, None, True], [False, True, True, True]),
  }
  report = {}
  for name, (labels, flags) in scenarios.items():
    arbiter = SyntheticArbiter()
    proposals = [arbiter.step(f(i, (2 if i == 0 else 8,), release_verified=flag))
                 for i, flag in enumerate(flags)]
    report[name] = {
      'proposal': proposals,
      'false_release_frames': sum(label is False and p is not None and p > 2
                                  for label, p in zip(labels, proposals)),
      'missed_release_frames': sum(label is True and p is not None and p < 8
                                   for label, p in zip(labels, proposals)),
      'unknown_label_frames': labels.count(None),
      'withdrawn_frames': proposals.count(None),
    }
  return report


class ReleaseLabelTests(unittest.TestCase):
  def test_release_label_falsification(self):
    r = release_label_report()
    self.assertEqual(r['correct_release']['proposal'], [2, 8, 8, 8])
    self.assertEqual(r['correct_release']['false_release_frames'], 0)
    self.assertEqual(r['early_release']['false_release_frames'], 2)
    self.assertEqual(r['missed_release']['missed_release_frames'], 3)
    self.assertEqual(r['unknown_label']['unknown_label_frames'], 2)
    self.assertEqual(r['unknown_label']['false_release_frames'], 0)
    self.assertEqual(r['unknown_label']['missed_release_frames'], 0)


class ContractTests(unittest.TestCase):
  def test_wrong_frame_type_withdraws(self):
    for bad in (None, {}, object()):
      a = SyntheticArbiter()
      a.step(f(0))
      self.assertIsNone(a.step(bad))
      self.assertIsNone(a.previous)

  def test_oversized_integer_withdraws(self):
    for bad in (f(1, (10**400,)), f(1, baseline=10**400)):
      a = SyntheticArbiter()
      a.step(f(0))
      self.assertIsNone(a.step(bad))
      self.assertIsNone(a.previous)

  def test_trace_alternation_tradeoff(self):
    r = synthetic_trace_report()['alternating']
    self.assertEqual((r['reference_changes'], r['proposal_changes']), (5, 1))
    self.assertEqual(r['hold_deficit_frame_units'], 6)
    self.assertEqual(r['paired_frames'], 6)

  def test_trace_unbounded_hold_is_exposed(self):
    r = synthetic_trace_report()['hold_without_release']
    self.assertEqual(r['hold_deficit_frame_units'], 120)
    self.assertEqual(r['proposal'][-1], 2)

  def test_trace_reacquisition_is_not_continuity(self):
    report = synthetic_trace_report()
    for name in ('stale_reacquisition', 'handover_reacquisition', 'session_reacquisition'):
      with self.subTest(name=name):
        r = report[name]
        self.assertEqual(r['withdrawn_frames'], 1)
        self.assertEqual(r['adjacent_pairs'], 0)
        self.assertEqual(r['cross_gap_deltas'], [4])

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
