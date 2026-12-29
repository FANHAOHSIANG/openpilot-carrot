"""Optional low-light optical hints for SR. Never feeds the signal or planner interfaces."""
import math

import cv2
import numpy as np


def _arrow(direction):
  template = np.zeros((16, 16), np.uint8)
  cv2.fillPoly(template, [np.int32([(0, 8), (8, 0), (8, 5), (15, 5), (15, 10), (8, 10), (8, 15)])], 1)
  return np.rot90(template, direction).astype(bool)


_LEFT, _UP = _arrow(0), _arrow(-1)


def _arrows(roi):
  """Both illuminated cores must resolve as separate left and straight silhouettes."""
  mask = (roi.sum(axis=2) >= 545).astype(np.uint8)
  count, _, stats, _ = cv2.connectedComponentsWithStats(mask)
  cores = sorted((int(x), int(y), int(w), int(h)) for x, y, w, h, area in stats[1:count] if area >= 28)
  if len(cores) != 2:
    return False
  (x, y, w, h), (u, v, a, b) = cores
  if x+w > u or abs(y+h/2-v-b/2) > .3*h or not .7 < h/b < 1.4:
    return False
  for (x, y, w, h), shape in zip(cores, (_LEFT, _UP), strict=True):
    if min(w, h) < 9 or not .65 < w/h < 1.46:
      return False
    tile = cv2.resize(mask[y:y+h, x:x+w], (16, 16), interpolation=cv2.INTER_NEAREST_EXACT).astype(bool)
    def score(pattern):
      return np.count_nonzero(tile & pattern) / np.count_nonzero(tile | pattern)
    if score(shape) < .61 or score(shape) < max(score(np.rot90(shape, k)) for k in (1, 2, 3)) + .04:
      return False
  return True


def candidates(image):
  """Fixed central ROAD crop, 744 x 320. Reject clutter and bright backgrounds."""
  if image.shape != (320, 744, 3) or image.dtype != np.uint8 or image[::8, ::8].mean() >= 70:
    return []
  h, s, v = cv2.split(cv2.cvtColor(image, cv2.COLOR_BGR2HSV))
  bright = (v >= 190) & (s <= 80)
  out = []
  for color, mask in (('red', ((h <= 9) | (h >= 169)) & (s >= 92) & (image[:, :, 2] >= 107)),
                      ('green', (h >= 57) & (h <= 99) & (s >= 87) & (image[:, :, 1] >= 110))):
    closed = cv2.morphologyEx((mask | bright).astype(np.uint8), cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
    count, labels, stats, _ = cv2.connectedComponentsWithStats(closed)
    if count > 480:
      return []
    for k in np.flatnonzero((stats[:, 3] >= 13) & (stats[:, 3] <= 48) & (stats[:, 2] >= 10)):
      x, y, w, height, area = map(int, stats[k])
      if not (k and x > 1 and y > 1 and x+w < 743 and y+height/2 <= 255 and w <= 93
              and .5 < w/height < 3.1 and area > w*height*.26):
        continue
      if color == 'red' and (not .58 < w/height < 1.58 or area < w*height*.42):
        continue
      roi = np.s_[y:y+height, x:x+w]
      part = labels[roi] == k
      if np.count_nonzero(mask[roi] & part) < max(12, area*.14) or v[roi][part].max() < 219 or np.count_nonzero(v[roi][part] >= 185) < 10:
        continue
      pad = max(w, height)//2
      if np.median(v[max(0, y-pad):y+height+pad, max(0, x-pad):x+w+pad]) > 72:
        continue
      arrow = color == 'green' and w > height*1.3 and _arrows(image[roi])
      out.append((color, x+w/2, y+height/2, w, height, arrow))
      if len(out) > 12:
        return []
  return out


def _same(a, b):
  return (a[0] == b[0] and .62 < b[4]/a[4] < 1.53
          and math.hypot(a[1]-b[1], a[2]-b[2]) < max(7., .88*max(a[4], b[4])))


def _switch(a, b):
  return (a[0] == 'red' and b[0] == 'green' and .48 <= b[4]/a[4] <= 1.45
          and abs(a[2]-b[2]) < .65*a[4] and .7*a[4] < b[1]-a[1] < 3.25*a[4])


class NightHints:
  def __init__(self):
    self.reset()

  def reset(self):
    self.block_green = 0
    self.last = None
    self.rows = []

  def update(self, frame, eof, boxes):
    # One-to-one, consecutive observations. Never reuse a missing exposure.
    if self.last is not None and (frame <= self.last[0] or not 0 < eof-self.last[1] <= 500_000_000):
      self.reset()
    self.last = frame, eof
    current = []
    for box in boxes:
      matches = [row for row in self.rows if _same(row[0], box)]
      if len(matches) == 1 and sum(_same(matches[0][0], b) for b in boxes) == 1:
        _, count, arrows = matches[0]
      elif box[0] == 'red':
        count = arrows = 0
      else:
        # Green signs and shop lighting alone cannot start a green track.
        red = [r for r, n, _ in self.rows if n >= 3 and _switch(r, box)]
        if matches or len(red) != 1 or any(_same(red[0], b) for b in boxes) or sum(_switch(red[0], b) for b in boxes) != 1:
          continue
        count = arrows = 0
      current.append((box, count+1, arrows+1 if box[5] else 0))
    self.rows = current
    seen = [(row, arrows) for row, count, arrows in current if count >= 3]
    if not seen:
      return None
    if len({r[0] for r, _ in seen}) > 1 or (seen[0][0][0] == 'green' and any(b[0] == 'red' for b in boxes)):
      self.block_green = eof + 750_000_000
      return 'mixed'
    if eof < self.block_green and seen[0][0][0] == 'green':
      return None
    if len(seen) == 1 and seen[0][1] >= 3:
      return 'leftUp'
    return seen[0][0][0]

  def annotate(self, packet, observations):
    road = next((f for f, _, _ in observations if f.name == 'road'), None)
    if (road is None or road.night is None or packet['sources'].get('road') != [road.frame, road.boot_eof]
        or packet.get('mixedLamp') or packet.get('srLamp') == 'conflict' or packet.get('signalHeads')):
      self.reset()
      return
    hint = self.update(road.frame, road.boot_eof, candidates(road.night))
    if hint:
      packet['srNight'] = hint
