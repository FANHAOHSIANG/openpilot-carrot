from types import SimpleNamespace

import numpy as np
import pytest

from openpilot.selfdrive.ui.parallax_scene import apply_scene, scene_for_display


@pytest.mark.parametrize('head', ['V4.0.7', 'V4.2.14', 'V4.3.1', 'V4.4.3', 'V4.4.4', 'V4.4.5', 'V4.4.6'])
def test_display_accepts_known_parallax_scenes(head):
  scene = SimpleNamespace(leads=[SimpleNamespace(x=[17.])])
  model = SimpleNamespace(parallaxHead=head, parallaxScene=scene)
  assert scene_for_display(model) is scene
  assert scene_for_display(SimpleNamespace(parallaxHead=head)) is None


@pytest.mark.parametrize('head', ['', 'V4.1.3', 'V4.4.6-extra', 'V4.4.7', 'unknown'])
def test_unknown_head_ignores_even_a_populated_scene(head):
  assert scene_for_display(SimpleNamespace(parallaxHead=head, parallaxScene=object())) is None
  assert scene_for_display(SimpleNamespace()) is None


def test_scene_preserves_camera_depth_height_and_points_outside_visible_range():
  camera = np.array([[0., 1., 3.], [5., 1., 2.], [20., 1., 1.]], dtype=np.float32)
  lines = [SimpleNamespace(raw_points=camera.copy()) for _ in range(6)]
  renderer = SimpleNamespace(_lane_lines=lines[:4], _road_edges=lines[4:])
  scene = SimpleNamespace(x=[1, 3, 5, 7, 9], laneLinesY=list(range(20)), roadEdgesY=list(range(20, 30)),
                          laneLineProbs=[.25, .5, .75, 1.], roadEdgeStds=list(range(10)))
  apply_scene(renderer, scene)
  for i, line in enumerate(lines):
    expected = camera.copy()
    expected[1, 1] = 5 * i + 2
    np.testing.assert_array_equal(line.raw_points, expected)
  np.testing.assert_array_equal(renderer._lane_line_probs, scene.laneLineProbs)
  np.testing.assert_array_equal(renderer._road_edge_stds, [0., 5.])


@pytest.mark.parametrize('x', [[0, 1, 2, 3], [0, 1, 2, 2, 3], [0, 1, 2, np.nan, 4]])
def test_invalid_scene_does_not_replace_camera_geometry(x):
  scene = SimpleNamespace(x=x, laneLinesY=[0.] * 20, roadEdgesY=[0.] * 10,
                          laneLineProbs=[1.] * 4, roadEdgeStds=[0.] * 10)
  camera = np.ones((3, 3), dtype=np.float32)
  lines = [SimpleNamespace(raw_points=camera.copy()) for _ in range(6)]
  renderer = SimpleNamespace(_lane_lines=lines[:4], _road_edges=lines[4:])
  apply_scene(renderer, scene)
  assert not hasattr(renderer, '_lane_line_probs')
  for line in lines:
    np.testing.assert_array_equal(line.raw_points, camera)
