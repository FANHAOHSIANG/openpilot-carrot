"""A single on-demand camera reader for all cockpit viewers. Never publishes to cereal."""
import asyncio
import json
import logging
import os
import sys
import time
from pathlib import Path

DEMAND = Path('/dev/shm/carrot-cockpit-viewer')
SPACE = DEMAND.with_name('carrot-sr-space-viewer')
IDLE = 4.


def space_wanted(params):
  try:
    return 0 <= time.monotonic() - float(SPACE.read_text()) < IDLE and wanted(params)
  except (OSError, ValueError):
    return False


def allowed(params):
  return bool(params is not None and params.get_bool('CarrotVisionEnabled') and
              params.get_bool('IsOnroad') and not params.get_bool('IsOffroad'))


class Vision:
  def __init__(self):
    self.next_check = self.next_space = self.retry = 0.
    self.child = self.start = None

  def watch(self, params, *, space=False):
    now = time.monotonic()
    if space and now >= self.next_space and allowed(params):
      self.next_space = now + 1.
      try:
        SPACE.write_text(str(now))
      except OSError:
        pass
    if now < self.next_check:
      return
    self.next_check = now + 1.
    if not allowed(params):
      return
    try:
      DEMAND.write_text(str(now))
    except OSError:
      return
    if now >= self.retry and (not self.start or self.start.done()) and (not self.child or self.child.returncode is not None):
      self.retry = now + 15.
      self.start = asyncio.create_task(self.launch())

  async def launch(self):
    try:
      self.child = await asyncio.create_subprocess_exec(sys.executable, '-m', __name__)
    except OSError:
      logging.exception('Unable to start cockpit camera reader')

  async def close(self, app):
    if self.start:
      await self.start
    if self.child and self.child.returncode is None:
      try:
        self.child.terminate()
        await asyncio.wait_for(self.child.wait(), 2.)
      except ProcessLookupError:
        pass
      except TimeoutError:
        self.child.kill()
        await self.child.wait()


def wanted(params):
  try:
    return 0 <= time.monotonic() - float(DEMAND.read_text()) < IDLE and allowed(params)
  except (OSError, ValueError):
    return False


def publish(path, row):
  tmp = path.with_suffix('.tmp')
  tmp.write_text(json.dumps(row, allow_nan=False, separators=(',', ':')))
  tmp.replace(path)


def mixed_lamp(image, box):
  """Multiple coloured apertures in one housing are not a lane-specific green."""
  import cv2
  import numpy as np

  x, y, w, h = box
  ih, iw = image.shape[:2]
  if not (0 < x < x+w < 1 and 0 < y < y+h < 1):
    return False
  left, top, right, bottom = round(x*iw), round(y*ih), round((x+w)*iw), round((y+h)*ih)
  dw, dh = right-left, bottom-top
  if dw < dh or dh < 5:
    return False
  hue, sat, val = cv2.split(cv2.cvtColor(image[top:bottom, left:right], cv2.COLOR_BGR2HSV))
  lit = (sat > 85) & (val >= 120)

  def centers(mask):
    _, _, stats, coords = cv2.connectedComponentsWithStats((lit & mask).astype(np.uint8))
    return [(u, v) for (_, _, width, height, area), (u, v) in zip(stats[1:], coords[1:], strict=True)
            if min(width, height) >= 2 and max(4, dw*dh*.009) <= area <= dw*dh*.33]

  red = centers((hue <= 8) | (hue >= 170))
  green = centers((hue >= 42) & (hue <= 95))
  return any(abs(a-x) > .23*dw and abs(b-y) < .38*dh for a, b in red for x, y in green)


def lamp_box(image, box):
  """Reject illuminated strips and refine an over-wide margin on a night housing."""
  import cv2
  import numpy as np
  from openpilot.selfdrive.ui.onroad.scene_signals import red_halo

  x, y, w, h = box
  if not (0 < x < x+w < 1 and 0 < y < y+h < 1):
    return None
  ih, iw = image.shape[:2]
  left, top, right, bottom = round(x*iw), round(y*ih), round((x+w)*iw), round((y+h)*ih)
  dw, dh = right-left, bottom-top
  if min(dw, dh) < 5:
    return None
  if dh > 1.6*dw:
    # At a gate a small round indicator above a long vertical LED bar
    # can look like the first lamp of a vertical traffic signal.
    hue, sat, val = cv2.split(cv2.cvtColor(image[top:bottom, left:right], cv2.COLOR_BGR2HSV))
    mask = ((hue <= 8) | (hue >= 170)) & (sat >= 65) & (val > 105)
    _, _, components, _ = cv2.connectedComponentsWithStats(mask.astype(np.uint8))
    for _, _, width, height, area in components[1:]:
      if height > .35*dh and height > 2.8*width and area > .38*height*width:
        return None
  elif 1.5*dh <= dw <= 2.3*dh and dh >= 12:
    # Reflectors can pad the left of a clipped, white-centred red lamp.
    # Never trim a second bright core or coloured red/green aperture.
    # Keep the existing single-core, dark-tail and red-annulus checks.
    hue, sat, val = cv2.split(cv2.cvtColor(image[top:bottom, left:right], cv2.COLOR_BGR2HSV))
    trim = round(dw*.12)
    edge = (val[:, :trim] >= 105) & (sat[:, :trim] >= 65)
    tones = hue[:, :trim]
    lit = edge & ((tones <= 8) | (tones >= 170) | ((tones >= 42) & (tones <= 95)))
    if (val[:, :trim].max() < 200 and not lit.any() and red_halo(hue, sat, val) is None and
        red_halo(hue[:, trim:], sat[:, trim:], val[:, trim:]) is not None):
      return ((left+trim)/iw, top/ih, (dw-trim)/iw, dh/ih)
  return box


class CockpitDetector:
  """One optional pass for horizontal lights. Only the ROAD lens sees this crop."""
  def __init__(self, detector):
    self.detector = detector
    self.spare = False
    self.anchors = {}

  def _reobserve(self, frame, boxes):
    # Never transfer image pixels or a lamp colour across different lenses.
    from openpilot.selfdrive.ui.onroad.scene_signals import refreshed_boxes, signal_housings

    def lit(image, box):
      return any(lamp[0] != 'unknown' for _, lamp in signal_housings(image, [box]))

    lights = [box for kind, box in boxes if kind == 'traffic light']
    anchor = self.anchors.pop(frame.name, None)
    if len(lights) > 1:
      return boxes
    if lights:
      x, y, w, h = lights[0]
      ih, iw = frame.image.shape[:2]
      if not (0 < x < x+w < 1 and 0 < y < y+h < .58 and 1.45*h*ih <= w*iw <= 5*h*ih):
        return boxes
      if lit(frame.image, lights[0]):
        self.anchors[frame.name] = (frame.frame, frame.stamp, frame.boot_eof, frame.image.copy(), lights)
        return boxes
    if anchor is None:
      return boxes
    number, stamp, eof, previous, reference = anchor
    dt = frame.stamp-stamp
    if not (previous.shape == frame.image.shape and frame.frame > number and 0 < dt <= .32 and 0 < frame.boot_eof-eof <= 320_000_000 and
            abs(dt-(frame.boot_eof-eof)*1e-9) < .06):
      return boxes
    # Re-use the existing unique, high-contrast template match. Re-sample
    # the lit component in this exposure and let SignalHeads check consensus.
    matches = refreshed_boxes(previous, frame.image, reference)
    if len(matches) != 1:
      return boxes
    match = matches[0]
    # A rising horizontal housing can reach the image boundary before the
    # luminous disc does. Use only complete pixels inside the current frame.
    if match[1] == 0 and match[3]*previous.shape[0] >= 12:
      pad = 1./previous.shape[0]
      match = (match[0], pad, match[2], match[3]-pad)
    if mixed_lamp(frame.image, match):
      frame.mixed_lamp = True
      return [(kind, box) for kind, box in boxes if kind != 'traffic light']
    match = lamp_box(frame.image, match)
    if match is None:
      return boxes
    a, b, w, h = match
    if lights:
      x, y, dw, dh = lights[0]
      # A tight detector crop can cut off the lamp. Only refine a box that
      # overlaps the same housing. Never merge neighbouring signal heads.
      overlap = max(0, min(a+w, x+dw)-max(a, x))*max(0, min(b+h, y+dh)-max(b, y))
      if overlap < .65*max(w*h, dw*dh):
        return boxes
    # A unique geometric match can survive a dark exposure. It never
    # renews the anchor clock, and it cannot supply a colour by itself.
    self.anchors[frame.name] = anchor
    if not lit(frame.image, match):
      return boxes
    return [(k, box) for k, box in boxes if k != 'traffic light'] + [('traffic light', match)]

  def detect_frame(self, frame):
    image = frame.image
    boxes = self.detector.detect(image)
    # Give the other lens priority when the main pass is slow. No crop-only
    # vehicle detections or colour guesses enter the scene.
    spare = self.spare and 0 <= time.monotonic() - frame.stamp < .145
    if frame.name == 'road' and spare and not any(k == 'traffic light' for k, _ in boxes):
      self._horizontal_crop(image, boxes)
      if (not any(k == 'traffic light' for k, _ in boxes) and 0 <= time.monotonic()-frame.stamp < .085
          and self._dark_halo_candidate(image)):
        self._horizontal_crop(image, boxes, detail=True)
    frame.mixed_lamp = False
    checked = []
    for kind, box in boxes:
      if kind == 'traffic light':
        if mixed_lamp(image, box):
          frame.mixed_lamp = True
          continue
        box = lamp_box(image, box)
        if box is None:
          continue
      checked.append((kind, box))
    if frame.name not in ('road', 'wide'):
      return checked
    if frame.mixed_lamp or not spare or not 0 <= time.monotonic() - frame.stamp < .2:
      self.anchors.pop(frame.name, None)
      return checked
    return self._reobserve(frame, checked)

  @staticmethod
  def _dark_halo_candidate(image):
    # Cheap proposal only. Require an actual detector box, colour sampling
    # and temporal confirmation downstream. Do not promote a taillight.
    h, w = image.shape[:2]
    patch = image[:h//3:2, round(.28*w):round(.72*w):2]
    if not patch.size or patch[::6, ::6].mean() >= 50:
      return False
    b, g, r = (patch[..., i] for i in range(3))
    return bool(((r > 165) & (g < 100) & (b < 135)).sum() >= 4 and ((r > 215) & (g > 200)).sum() >= 3)

  def _horizontal_crop(self, image, boxes, detail=False):
    import cv2
    h, w = image.shape[:2]
    x0, y1 = (round(.28*w), round(.33*h)) if detail else (round(.247*w), round(.472*h))
    if x0 < 32 or y1 < 48:
      return
    crop = cv2.rotate(image[:y1, x0:w-x0], cv2.ROTATE_90_CLOCKWISE)
    for kind, (x, y, width, height) in self.detector.detect(crop):
      if kind != 'traffic light' or not (0 < x < x+width < 1 and 0 < y < y+height < 1):
        continue
      # Map the housing back to the unrotated exposure. Tony's colour sampling
      # and temporal association run on that frame, never on the rotated crop.
      span = w-2*x0
      bw, bh = height*span, width*y1
      if bh >= 5 and 1.45*bh <= bw <= 5*bh:
        boxes.append((kind, (float((x0+y*span)/w), float((1-x-width)*y1/h), float(bw/w), float(bh/h))))


def main():
  from openpilot.common.params import Params
  params = Params()
  if not wanted(params):
    return
  os.nice(15)
  cores = os.sched_getaffinity(0) & {1, 2, 3}
  if not cores:
    return
  os.sched_setaffinity(0, cores)
  import cv2
  from msgq.visionipc import VisionIpcClient, VisionStreamType
  from openpilot.cereal import messaging
  from openpilot.selfdrive.ui.onroad import scene_objects as scene, scene_yolo_preview as preview
  from openpilot.selfdrive.ui.onroad.scene_occupancy import camera_clock
  from openpilot.selfdrive.ui.onroad.scene_parking import ParkingWatch
  from .sr108.wide116 import CockpitSpace
  from .sr108.tracks116 import DisplayTracks
  from .sr108.night116 import NightHints

  cv2.setNumThreads(1)
  detector = CockpitDetector(scene.RoadDetector(threads=1))
  budget = scene.SceneCpuBudget(cores)
  sm = messaging.SubMaster(['liveCalibration', 'deviceState', 'roadCameraState', 'wideRoadCameraState', 'carState', 'livePose'])
  parking, occupancy = ParkingWatch(), CockpitSpace(idle_cores=cores)
  tracks = DisplayTracks()
  night = NightHints()
  lenses = [scene.Lens(name, VisionIpcClient('camerad', stream, True), signals=True)
            for name, stream in (('road', VisionStreamType.VISION_STREAM_ROAD), ('wide', VisionStreamType.VISION_STREAM_WIDE_ROAD))]
  for lens in lenses:
    lens.parking = parking
  while wanted(params):
    time.sleep(.2)
    sm.update(0)
    now = time.monotonic()
    occupancy.poll(now, viewer=space_wanted(params))
    if not sm.valid['deviceState'] or not budget.available(sm['deviceState'].cpuUsagePercent, sm.logMonoTime['deviceState'] * 1e-9, now):
      occupancy.spare = False
      night.reset()
      continue
    occupancy.admitted = budget.spare(sm['deviceState'].cpuUsagePercent, sm.logMonoTime['deviceState'] * 1e-9, now)
    detector.spare = occupancy.admitted and sum(100-sm['deviceState'].cpuUsagePercent[i] for i in cores) > 110
    occupancy.spare = detector.spare and space_wanted(params)
    parking.tick(sm, now)
    # Acquire both images before inference. combine() rejects pairs over 80 ms apart.
    lenses[0].night_hints = detector.spare
    frames = [(lens, lens.capture(sm, occupancy)) for lens in lenses]
    observations = []
    for lens, frame in frames:
      if frame is None or not wanted(params) or camera_clock() - frame.boot_eof * 1e-9 >= .35:
        continue
      parking.observe(frame.parking, frame.stamp, time.monotonic())
      observations.append((frame, *lens.classify(frame, detector)))
      if lens.name == 'road':
        publish(preview.PACKET, dict(lens='road', frame=frame.frame, stamp=frame.stamp, eof=frame.boot_eof,
                                     imageBoxes=preview.live_boxes(frame.boxes), imageSize=frame.size, labels=[]))
    if observations and wanted(params):
      packet = scene.combine(observations)
      tracks.annotate(packet, [f for f, _, _ in observations])
      night.annotate(packet, observations)
      if scene.fresh_packet(packet, time.monotonic(), camera_clock()):
        publish(scene.PACKET, packet)
    else:
      tracks.reset()
      night.reset()
    budget.completed('cpu', now, time.monotonic())


if __name__ == '__main__':
  main()
