"""The display can discard a proven zero-length arrival, never a real edge."""
from copy import deepcopy
from unittest import TestCase
from unittest.mock import Mock

from . import _display_route143, directions
from .offline_route import complete


def run143(points, arrival, edges, kind='arrive'):
  def line(p, k):
    return {'geometry': {'coordinates': p}, 'maneuver': {'type': k}, 'duration': 15, 'name': '國道3號'}
  steps = [line(points, 'depart'), line(arrival, kind)]
  route = {'routes': [{'duration': 30, 'distance': 2218, 'legs': [{'steps': steps}]}]}
  raw = complete(route, edges, 'zh')
  router = Mock()
  router.route.return_value = raw
  plan = directions(router, (), None, 'fast')
  original = deepcopy(plan)
  response = {'id': 1, **plan}
  _display_route143(response)
  assert '_display_shape143' not in response and plan == original
  return plan, response


A, B, C, D = [[120.524925, 22.497158 + i*.01] for i in range(4)]
EDGE = {'begin_shape_index': 0, 'end_shape_index': 1, 'speed_limit': 110, 'road_class': 'motorway', 'use': 'road'}


class TestDisplayProfile143(TestCase):
  def test_duplicate_arrival(self):
    plan, shown = run143([A, B, C], [C, C], [dict(EDGE, end_shape_index=2)])
    self.assertEqual(plan['profile'], [[0, 110, 'motorway', 'road'], [2, None, '', '']])
    self.assertEqual(shown['profile'], [[0, 110, 'motorway', 'road']])
    for item in ('path', 'steps', 'duration', 'distance'):
      self.assertEqual(plan[item], shown[item])

  def test_preserve_unknown_and_ramp(self):
    edge = dict(EDGE, begin_shape_index=2, end_shape_index=3, speed_limit=60, use='ramp')
    plan, shown = run143([A, B, C, D], [D, D], [EDGE, edge])
    self.assertEqual(shown['profile'], [[0, 110, 'motorway', 'road'], [1, None, '', ''], [2, 60, 'motorway', 'ramp']])
    self.assertEqual(plan['profile'][:-1], shown['profile'])
    _, unknown = run143([A, B, C], [C, C], [])
    self.assertEqual(unknown['profile'], [[0, None, '', '']])

  def test_never_guess(self):
    for road, end in (([A, B, B, C], [C, C]), ([A, B, C], [B, D]), ([A, B, C], [C, C, C])):
      plan, shown = run143(road, end, [EDGE])
      self.assertTrue(plan['profile'])
      self.assertEqual(shown['profile'], [])
      self.assertEqual(shown['profileState143'], 'profile_shape')
    _, unproven = run143([A, B, C], [C, C], [EDGE], 'turn')
    self.assertEqual(unproven['profile'], [])

  def test_regular_arrival_and_nonempty_tail(self):
    plan, shown = run143([A, B, C], [C], [EDGE])
    self.assertEqual(plan['profile'], shown['profile'])
    ramp = dict(EDGE, begin_shape_index=2, end_shape_index=3, use='ramp')
    plan, shown = run143([A, B, C], [C, C], [EDGE, ramp])
    self.assertEqual(plan['profile'], shown['profile'])  # rejected downstream, never trimmed
