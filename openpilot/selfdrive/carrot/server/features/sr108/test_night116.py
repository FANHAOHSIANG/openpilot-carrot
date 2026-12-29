"""SR display-only contracts. Fixtures are not evidence of on-road accuracy."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import cv2
import numpy as np

from openpilot.selfdrive.ui.onroad import scene_objects as scene
from .night116 import NightHints, _LEFT, _UP, _arrows, candidates
from .test_tracks116 import frame, worker
from .scene116 import observations


RED = ('red', 200., 97., 16, 17, False)
GREEN = ('green', 224., 97., 29, 17, True)
OTHER = ('red', 344., 175., 20, 20, False)


class TestNight(TestCase):
  def setUp(self):
    self.hints = NightHints()
    self.n = 0

  def send(self, *boxes):
    self.n += 1
    return self.hints.update(self.n, self.n*200_000_000, boxes)

  def test_green_requires_observed_change_and_current_exposure(self):
    for _ in range(4):
      self.assertIsNone(self.send(GREEN))
    self.assertEqual([self.send(RED) for _ in range(3)], [None, None, 'red'])
    self.assertEqual([self.send(GREEN) for _ in range(3)], [None, None, 'leftUp'])
    self.assertIsNone(self.send())
    self.assertIsNone(self.send(GREEN))
    for _ in range(3):
      self.send(RED)
    self.n += 4
    self.assertEqual([self.send(GREEN) for _ in range(3)], [None]*3)

  def test_two_directions_and_intermittent_red(self):
    for _ in range(3):
      self.send(RED, OTHER)
    for _ in range(3):
      state = self.send(GREEN, OTHER)
    self.assertEqual(state, 'mixed')
    self.assertIsNone(self.send(GREEN))
    self.assertEqual(self.send(GREEN, OTHER), 'mixed')

  def test_split_or_old_frames_never_confirm(self):
    for _ in range(5):
      self.assertIsNone(self.hints.update(2, 1, [RED]))
    for _ in range(4):
      self.assertIsNone(self.send(RED, RED))
    self.hints.reset()
    for _ in range(3):
      self.send(RED)
    self.assertEqual([self.send(GREEN, GREEN) for _ in range(3)], [None]*3)

  def test_arrows_are_not_a_pair_of_round_lamps(self):
    img = np.zeros((20, 40, 3), np.uint8)
    for x in (10, 30):
      cv2.circle(img, (x, 10), 7, (255, 255, 255), -1)
    self.assertFalse(_arrows(img))
    img.fill(0)
    img[2:18, 2:18][_LEFT] = 255
    img[2:18, 22:38][_UP] = 255
    self.assertTrue(_arrows(img))
    self.assertFalse(_arrows(img[:, ::-1]))

  def test_cockpit_only_and_deadline(self):
    img = np.zeros((320, 744, 3), np.uint8)
    cv2.circle(img, (230, 90), 12, (10, 20, 240), -1)
    self.assertEqual(len(candidates(img)), 1)
    for t in (20., 20.2, 20.4):
      f = frame('road', t)
      f.night = img
      obs = [(f, [], {})]
      packet = scene.combine(obs)
      self.hints.annotate(packet, obs)
    self.assertEqual(packet['srNight'], 'red')
    self.assertFalse(packet['signalHeads'])
    with TemporaryDirectory() as d, patch.object(scene, 'PACKET', Path(d)/'p'), patch.object(scene, 'camera_clock', return_value=t+.01):
      worker.publish(scene.PACKET, packet)
      row = observations(t+.1, False)
      self.assertEqual(row['night116'], 'red')
      self.assertFalse(row['lamps'])
      self.assertLessEqual(row['nightMs'], 250)
      self.assertNotIn('night116', observations(t+.36, False))
    for flag in ({'mixedLamp': True}, {'srLamp': 'conflict'}, {'sources': {'wide': [1, 1]}}, {'signalHeads': {'road': [1]}}):
      self.hints.rows = [(RED, 5, 0)]
      packet = {**scene.combine(obs), **flag}
      self.hints.annotate(packet, obs)
      self.assertFalse(self.hints.rows)
      self.assertNotIn('srNight', packet)
