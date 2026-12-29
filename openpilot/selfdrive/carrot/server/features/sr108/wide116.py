"""SR-only side views from the calibrated wide camera. No control or distance-fusion output."""
import json
import logging
import math
import time
from concurrent.futures import ThreadPoolExecutor

import numpy as np

from openpilot.selfdrive.ui.onroad import scene_occupancy as occ
from openpilot.selfdrive.ui.onroad.scene_depth import reconstruct

WIDE = occ.PACKET.with_name('carrot-sr-wide-surface.json')
ROI = (0, 0, 224, 126)
MAX_AGE = .6
logger = logging.getLogger(__name__)


def side_view(image, crop, size, focal, inverse, side):
  """Render a pinhole view of one shoulder at the network's training field of view."""
  import cv2

  # The same virtual ray must be used for image sampling and metric reconstruction.
  # The output of the network is optical Z in this *virtual* view.
  w, h = size
  f = 112 / occ.HALF_X
  angle = side * .212
  c, s = math.cos(angle), math.sin(angle)
  virtual = np.array([[1/f, 0., -112/f], [0., 1/f, -63/f], [0., 0., 1.]])
  rotation = np.array([[c, 0., s], [0., 1., 0.], [-s, 0., c]])
  sensor = np.array([[focal, 0., w/2], [0., focal, h/2], [0., 0., 1.]])
  rays = sensor @ rotation @ virtual
  x, y, _, _ = crop
  # Native NV12 crop, BGR, no horizontal flip. OpenCV samples at pixel centres.
  at = np.array([[1., 0., .5], [0., 1., .5], [0., 0., 1.]])
  transform = np.array([[1., 0., -x-.5], [0., 1., -y-.5], [0., 0., 1.]]) @ rays @ at
  patch = cv2.warpPerspective(image, transform, (224, 126), flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP)
  # Use the same conservative central radius as object and lamp placement on WIDE.
  u, v = np.meshgrid(3.5*(np.arange(64)+.5), 3.5*(np.arange(36)+.5))
  a, b, z = np.einsum('ij,jkl->ikl', rotation @ virtual, np.stack((u, v, np.ones_like(u))))
  valid = (np.hypot(a, b) <= .6*z) & (side*a > .27*z)
  return patch, inverse @ rays, valid


def candidates(ground, cells):
  """Keep neighbouring measured returns only. Do not fill between them or behind a raised return."""
  samples = {}
  for x, y, z in ground:
    if 2 <= x <= 22 and abs(y) < 8 and abs(z) <= .18:
      samples.setdefault((math.floor(x), math.floor(y)), (x, y, z))
  keep = []
  for (i, j), (x, y, z) in samples.items():
    if any(a <= x+1 and abs(b-a*y/x) < 1.1 for a, b, _ in cells):
      continue
    # An isolated low surface or a step up is insufficient.
    if any((i+di, j+dj) in samples and abs(samples[i+di, j+dj][2]-z) < .10
           for di, dj in ((0,1), (0,-1), (1,0), (-1,0), (1,1), (-1,-1), (1,-1), (-1,1))):
      keep.append((x, y, z))
  return keep[:96]


def lifetime(motion):
  speed, rate = motion
  return min(MAX_AGE, 2/max(speed, .01), .10/max(abs(rate), .01))


class CockpitSpace(occ.SceneOccupancy):
  """Spare slots in the single FRONT executor. Never start a second ONNX session."""
  def __init__(self, **kwargs):
    super().__init__(**kwargs)
    self.spare = False
    self.wide_generation = 0
    self.wide_calibration = None
    self.wide_after = 0.
    self.left_first = True

  def clear_wide(self):
    with self.lock:
      if self.wide_calibration is not None:
        self.wide_generation += 1
        self.wide_calibration = None
        WIDE.unlink(missing_ok=True)

  def invalidate(self):
    super().invalidate()
    self.clear_wide()

  def offer_wide(self, buf, stamp, eof, inverse, calib, focal, resize, *, frame_id, motion):
    if (not self.enabled or inverse is None or len(calib) != 7 or not motion or
        not (0 <= motion[0] < 14 and abs(motion[1]) < .65 and focal > 0)):
      self.clear_wide()
      return
    if self.wide_calibration is not None and not np.allclose(self.wide_calibration, calib, atol=.002, rtol=.004):
      self.clear_wide()
    self.wide_calibration = tuple(calib)
    if not (self.admitted and self.spare) or self.job is not None or stamp < self.wide_after:
      return
    if self.last_calibration is not None and stamp <= self.next_frame <= stamp+MAX_AGE:
      return  # reserve the next main-camera slot
    if not 0 <= occ.camera_clock()-eof*1e-9 < .16 or frame_id != buf.frame_id:
      return
    w, h = buf.width, buf.height
    rw, rh = math.ceil(.64*focal/2)*2, math.ceil(.24*focal/2)*2
    x, y = w//4*2, h//4*2
    crop = x-rw, y-rh, x+rw, y+rh
    if x < rw or y < rh or x+rw > w or y+rh > h:
      return
    bgr = resize(buf, 2*rw, 2*rh, crop)
    if frame_id != buf.frame_id:
      return
    if self.pool is None:
      self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix='scene-occupancy')
    sides = (-1, 1) if self.left_first else (1, -1)
    self.left_first = not self.left_first
    self.wide_after = stamp + 2.5
    self.job = self.pool.submit(self.wide_infer, bgr, crop, (w, h), focal, inverse, calib[-1],
                                stamp, eof, self.wide_generation, frame_id, motion, sides)

  def wide_infer(self, bgr, crop, size, focal, inverse, height, stamp, eof, generation, frame_id, motion, sides):
    def valid():
      return (self.enabled and self.admitted and self.spare and self.wide_generation == generation
              and 0 <= occ.camera_clock()-eof*1e-9 < lifetime(motion)
              and 0 <= time.monotonic()-stamp < lifetime(motion))
    cells, ground = [], []
    try:
      for side in sides:
        if not valid():
          return True
        patch, projection, mask = side_view(bgr, crop, size, focal, inverse, side)
        grids = self.predict(patch, eof)
        if grids is None or not valid():
          return True
        occupied, free = grids
        elevated, _, _ = reconstruct(np.where(mask, occupied, 0.), free, projection, height, ROI, ground=ground)
        cells.extend(c for c in elevated if c[0] <= 22 and abs(c[1]) <= 9)
        if time.monotonic()-stamp > lifetime(motion)*.45:
          break
      row = dict(stamp=stamp, bootEof=eof, frame=frame_id, motion=motion, cells=cells[:96], ground=candidates(ground, cells))
      with self.lock:
        if valid():
          tmp = WIDE.with_suffix('.tmp')
          tmp.write_text(json.dumps(row, allow_nan=False, separators=(',', ':')))
          tmp.replace(WIDE)
    except Exception as exc:
      self.wide_after = time.monotonic()+30
      logger.warning('SR wide sample unavailable: %s', exc)
    return True  # a late or unsupported side view must not back off ROAD


def add_wide(data, now):
  source = occ.read_surface(now, source=WIDE)
  if source.motion is None:
    return
  deadline = source.expires - occ.MAX_AGE + lifetime(source.motion)
  view = source.display(now)
  if view.frame < 0 or deadline <= now or not (view.cells or view.ground):
    return
  data.update(wideMs=int((deadline-now)*1000), wideGround=[[round(x, 2), round(y, 2)] for x,y,_ in view.ground],
              wideCells=[[round(x, 2), round(y, 2)] for x,y,_ in view.cells])
