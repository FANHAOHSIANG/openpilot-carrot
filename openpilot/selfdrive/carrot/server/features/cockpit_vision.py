"""A single on-demand camera reader for all cockpit viewers. Never publishes to cereal."""
import asyncio
import json
import logging
import os
import sys
import tempfile
import time
from pathlib import Path

if __package__:
  from .pressure144 import DisplayPressure
else:  # Standalone SR replay places the features directory on sys.path.
  from pressure144 import DisplayPressure

DEMAND = Path('/dev/shm/carrot-cockpit-viewer')
AUX = DEMAND.with_name('carrot-sr-aux-viewer')
SPACE = DEMAND.with_name('carrot-sr-space-viewer')
DETAIL = DEMAND.with_name('carrot-sr131-head-viewer')
IDLE = 4.
HEALTH = DEMAND.with_name('carrot-sr-vision-health.json')
ROAD_READY = DEMAND.with_name('carrot-sr-road-ready.json')


def atomic_text(path, data):
  # The reader runs in a different process. Never expose a truncated lease.
  out = tempfile.NamedTemporaryFile('w', dir=path.parent, delete=False)
  tmp = Path(out.name)
  try:
    with out:
      out.write(data)
    tmp.replace(path)
  finally:
    tmp.unlink(missing_ok=True)


def active(path):
  try:
    stamp = float(path.read_text())
    return 0 <= time.monotonic() - stamp < IDLE
  except (OSError, ValueError):
    return False


def space_wanted(params):
  return active(SPACE) and wanted(params)


def allowed(params):
  return bool(params is not None and params.get_bool('CarrotVisionEnabled') and
              params.get_bool('IsOnroad') and not params.get_bool('IsOffroad'))


class Vision:
  def __init__(self):
    self.next_check = self.next_aux = self.next_space = self.retry = 0.
    self.child = self.start = None
    self.last_demand = None
    self.pressure144 = DisplayPressure()
    self.resumed = False
    self.next_stats = 0.
    self.stats = None

  def watch(self, params, *, space=False, auxiliary=False):
    now = time.monotonic()
    live = self.child is not None and self.child.returncode is None
    if not self.pressure144.allow(running=live or bool(self.start and not self.start.done())):
      return
    if space and now >= self.next_space and allowed(params):
      self.next_space = now + 1.
      try:
        atomic_text(SPACE, str(now))
      except OSError:
        pass
    if now < (self.next_aux if auxiliary else self.next_check):
      return
    if auxiliary:
      self.next_aux = now + 1.
    else:
      self.next_check = now + 1.
    if not allowed(params):
      return
    try:
      atomic_text(AUX if auxiliary else DEMAND, str(now))
    except OSError:
      return
    # A clean idle stop is not a crash. The old process may still be
    # exiting on the first poll after the gap; remember the gap until exit.
    if self.last_demand is not None and now-self.last_demand >= IDLE:
      self.resumed = True
    if self.resumed and self.child is not None and self.child.returncode == 0:
      self.retry = now
    self.last_demand = now
    if now >= self.retry and (not self.start or self.start.done()) and (not self.child or self.child.returncode is not None):
      self.resumed = False
      self.retry = now + 15.
      self.start = asyncio.create_task(self.launch())

  def request_heads(self, params):
    now = time.monotonic()
    if now >= getattr(self, 'next_heads', 0.) and allowed(params):
      self.next_heads = now + 1.
      try:
        atomic_text(DETAIL, str(now))
      except OSError:
        pass

  def diagnostics(self):
    # Optional counters on the already paired SR channel only. Never forward
    # file contents or unbounded values, and never use them to extend a TTL.
    now = time.monotonic()
    if now < self.next_stats:
      return self.stats
    self.next_stats, self.stats = now + 1., None
    try:
      with HEALTH.open() as f:
        row = json.loads(f.read(512))
      if not 0 <= time.monotonic()-row['stamp'] < 3.:
        return None
      state = row['state']
      if state not in ('cpu_sample', 'cooldown', 'busy', 'published', 'write_failed', 'misses', 'late'):
        return None
      counts = {k: row[k] for k in ('road', 'wide', 'paired', 'late', 'misses', 'faults')}
      if all(type(v) is int and 0 <= v < 2**53 for v in counts.values()):
        for key in ('headRuns', 'headOK', 'headUs', 'headHolds'):
          if type(row.get(key)) is int and 0 <= row[key] < 2**53:
            counts[key] = row[key]
        self.stats = dict(counts, state=state)
    except (OSError, KeyError, TypeError, ValueError):
      pass
    return self.stats

  async def launch(self):
    self.child = None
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
  return (active(DEMAND) or active(AUX)) and allowed(params)


def publish(path, row):
  atomic_text(path, json.dumps(row, allow_nan=False, separators=(',', ':')))


class StreamStats:
  """One small, local, replace-only health record. No images, tracks or locations."""
  def __init__(self):
    self.next_write = 0.
    self.counts = dict(road=0, wide=0, paired=0, late=0, misses=0, faults=0)

  def note(self, state, sources=()):
    if state == 'published':
      for lens in ('road', 'wide'):
        self.counts[lens] += int(lens in sources)
      self.counts['paired'] += int('road' in sources and 'wide' in sources)
    elif state in ('late', 'misses'):
      self.counts[state] += 1
    now = time.monotonic()
    if now >= self.next_write:
      self.next_write = now + 1.
      try:
        publish(HEALTH, dict(stamp=now, state=state, **self.counts))
      except OSError:
        pass


def per_camera(lens, stats, callback, *args):
  # One transient camera / decoder error must not kill the other lens.
  try:
    return callback(*args)
  except Exception:
    stats.counts['faults'] += 1
    if stats.counts['faults'] in (1, 10) or stats.counts['faults'] % 100 == 0:
      logging.exception('SR camera sample skipped: %s', lens.name)
    return None


def road_ready(frame, objects, now):
  # The SR-only fallback carries no signal colour, auxiliary hints or saved
  # tracks. Keep both exposure clocks, never stamp the time inference ended.
  # After one SR poll period, make the first result available without
  # replacing the merged scene used by other displays.
  if frame.name == 'road' and .135 <= now-frame.stamp < .65:
    publish(ROAD_READY, dict(eof=round(frame.stamp*1e9), bootEof=frame.boot_eof, objects=objects[:24]))


def camera_budget(sm, budget, now):
  if not sm.valid['deviceState']:
    return 'cpu_sample'
  usage, stamp = sm['deviceState'].cpuUsagePercent, sm.logMonoTime['deviceState'] * 1e-9
  if not (budget.cores and max(budget.cores) < len(usage) and 0 <= now-stamp < 1.5 and
          all(0 <= usage[c] <= 100 for c in budget.cores)):
    return 'cpu_sample'
  idle = sum(100-usage[c] for c in budget.cores)
  if not budget.available(usage, stamp, now):
    return 'busy' if idle <= 50 else 'cooldown'
  return 'spare' if idle > 110 else 'objects'


def finish_cycle(budget, detector, started, finished):
  # EfficientDet has its own admission rule. The separate 'cpu' rule is
  # the longer YOLOX cooldown and was leaving gaps even at low load.
  budget.completed(detector.detector.last_backend, started, finished)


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
    self.detail = None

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
    # Tap a maximum of one existing ROI before mixed_lamp rejects it. Neither
    # its boxes nor its verdicts are returned to vehicle or camera consumers.
    if self.detail is not None and frame.name == 'road':
      self.detail.observe(frame, boxes, spare, time.monotonic())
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
  if not wanted(params) or not DisplayPressure().allow():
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
  from .sr108.light_heads131 import LampDetail

  cv2.setNumThreads(1)
  detector = CockpitDetector(scene.RoadDetector(threads=1))
  budget = scene.SceneCpuBudget(cores)
  sm = messaging.SubMaster(['liveCalibration', 'deviceState', 'roadCameraState', 'wideRoadCameraState', 'carState', 'livePose'])
  parking, occupancy = ParkingWatch(), CockpitSpace(idle_cores=cores)
  tracks = DisplayTracks()
  night = NightHints()
  detail = LampDetail()
  lenses = [scene.Lens(name, VisionIpcClient('camerad', stream, True), signals=True)
            for name, stream in (('road', VisionStreamType.VISION_STREAM_ROAD), ('wide', VisionStreamType.VISION_STREAM_WIDE_ROAD))]
  for lens in lenses:
    lens.parking = parking
  stats, optional_after, aux_after = StreamStats(), 0., 0.
  paint_after = 0.
  pressure = DisplayPressure()
  while wanted(params) and pressure.allow(running=True):
    time.sleep(.2)
    if not wanted(params):
      break
    sm.update(0)
    now = time.monotonic()
    # Keep a low-rate ROAD pass for local lamps and available surfaces.
    # Another cockpit viewer or any fallback request always has precedence.
    auxiliary = not active(DEMAND)
    if auxiliary and now < aux_after:
      continue
    if auxiliary:
      aux_after = now + .48
    space = space_wanted(params)
    occupancy.poll(now, viewer=space)
    slot = camera_budget(sm, budget, now)
    if slot not in ('objects', 'spare'):
      occupancy.admitted = occupancy.spare = False
      night.reset()
      detail.reset()
      stats.note(slot)
      continue
    detector.spare = slot == 'spare' and now >= optional_after
    detector.detail = detail if detector.spare and active(DETAIL) else None
    if detector.detail is None:
      detail.reset()
    lenses[0].sr_detail = detector.detail
    occupancy.admitted = occupancy.spare = detector.spare and space
    parking.tick(sm, now)
    # Acquire both images before inference. combine() rejects pairs over 80 ms apart.
    lenses[0].night_hints = detector.spare
    capture = lenses if not auxiliary or (space and detector.spare) else lenses[:1]
    frames = [(lens, per_camera(lens, stats, lens.capture, sm, occupancy)) for lens in capture]
    observations = []
    for lens, frame in frames:
      if auxiliary and lens.name == 'wide':
        continue  # capture() already offered the optional surface
      if frame is None or not wanted(params) or not 0 <= camera_clock()-frame.boot_eof*1e-9 < .35:
        continue
      parking.observe(frame.parking, frame.stamp, time.monotonic())
      result = per_camera(lens, stats, lens.classify, frame, detector)
      if result is None:
        continue
      observations.append((frame, *result))
      if lens.name == 'road' and detector.spare and now >= paint_after and not frame.standstill:
        paint_after = now + .20
        try:
          if __package__:
            from . import paint144
          else:
            import paint144
          stamp144 = time.monotonic() - (camera_clock()-frame.boot_eof*1e-9)
          marks144 = paint144.sample(frame)
          if marks144 and time.monotonic() - stamp144 < .35:
            atomic_text(paint144.FILE, json.dumps([stamp144, marks144]))
        except Exception:
          paint_after = now + 10.
      if lens.name == 'road' and wanted(params):
        try:
          if any(other.name == 'wide' and image is not None for other, image in frames):
            road_ready(frame, result[0], time.monotonic())
          publish(preview.PACKET, dict(lens='road', frame=frame.frame, stamp=frame.stamp, eof=frame.boot_eof,
                                       imageBoxes=preview.live_boxes(frame.boxes), imageSize=frame.size, labels=[]))
        except (OSError, ValueError, TypeError):
          stats.counts['faults'] += 1
    if observations and wanted(params):
      packet = scene.combine(observations)
      tracks.annotate(packet, [f for f, _, _ in observations])
      night.annotate(packet, observations)
      if detector.detail is not None:
        try:
          detail.attach(packet, [frame for frame, _, _ in observations])
        except Exception:
          detail.reset()
          stats.counts['faults'] += 1
        stats.counts.update(detail.stats)
      if scene.fresh_packet(packet, time.monotonic(), camera_clock()):
        try:
          publish(scene.PACKET, packet)
          stats.note('published', packet['sources'])
        except (OSError, ValueError, TypeError):
          stats.counts['faults'] += 1
          stats.note('write_failed')
      else:
        stats.note('late')
    else:
      tracks.reset()
      night.reset()
      detail.reset()
      stats.note('misses')
    finished = time.monotonic()
    if finished-now >= .18:
      optional_after = finished + 5.
    finish_cycle(budget, detector, now, finished)


if __name__ == '__main__':
  main()
