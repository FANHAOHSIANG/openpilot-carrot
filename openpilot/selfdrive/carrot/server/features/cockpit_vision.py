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


class CockpitDetector:
  """One optional pass for horizontal lights. Only the ROAD lens sees this crop."""
  def __init__(self, detector):
    self.detector = detector
    self.spare = False

  def detect_frame(self, frame):
    import cv2
    image = frame.image
    boxes = self.detector.detect(image)
    # Give the other lens priority when the main pass is slow. No crop-only
    # vehicle detections or colour guesses enter the scene.
    if (frame.name != 'road' or not self.spare or any(k == 'traffic light' for k, _ in boxes)
        or not 0 <= time.monotonic() - frame.stamp < .145):
      return boxes
    h, w = image.shape[:2]
    x0, y1 = round(.247 * w), round(.472 * h)
    if x0 < 32 or y1 < 48:
      return boxes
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
    return boxes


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
  from openpilot.selfdrive.ui.onroad.scene_occupancy import SceneOccupancy, camera_clock
  from openpilot.selfdrive.ui.onroad.scene_parking import ParkingWatch

  cv2.setNumThreads(1)
  detector = CockpitDetector(scene.RoadDetector(threads=1))
  budget = scene.SceneCpuBudget(cores)
  sm = messaging.SubMaster(['liveCalibration', 'deviceState', 'roadCameraState', 'wideRoadCameraState', 'carState', 'livePose'])
  parking, occupancy = ParkingWatch(), SceneOccupancy(idle_cores=cores)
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
      continue
    occupancy.admitted = budget.spare(sm['deviceState'].cpuUsagePercent, sm.logMonoTime['deviceState'] * 1e-9, now)
    detector.spare = occupancy.admitted and sum(100-sm['deviceState'].cpuUsagePercent[i] for i in cores) > 110
    parking.tick(sm, now)
    # Acquire both images before inference. combine() rejects pairs over 80 ms apart.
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
    finished = time.monotonic()
    budget.completed('cpu', now, finished)
    if observations and wanted(params):
      packet = scene.combine(observations)
      if scene.fresh_packet(packet, finished, camera_clock()):
        publish(scene.PACKET, packet)


if __name__ == '__main__':
  main()
