"""A single on-demand camera reader for all cockpit viewers. Never publishes to cereal."""
import asyncio
import json
import logging
import os
import sys
import time
from pathlib import Path

DEMAND = Path('/dev/shm/carrot-cockpit-viewer')
IDLE = 4.


def allowed(params):
  return bool(params is not None and params.get_bool('CarrotVisionEnabled') and
              params.get_bool('IsOnroad') and not params.get_bool('IsOffroad'))


class Vision:
  def __init__(self):
    self.next_check = self.retry = 0.
    self.child = self.start = None

  def watch(self, params):
    now = time.monotonic()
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
  detector = scene.RoadDetector(threads=1)
  budget = scene.SceneCpuBudget(cores)
  sm = messaging.SubMaster(['liveCalibration', 'deviceState', 'roadCameraState', 'wideRoadCameraState', 'carState', 'livePose'])
  parking, occupancy = ParkingWatch(), SceneOccupancy()
  lenses = [scene.Lens(name, VisionIpcClient('camerad', stream, True), signals=True)
            for name, stream in (('road', VisionStreamType.VISION_STREAM_ROAD), ('wide', VisionStreamType.VISION_STREAM_WIDE_ROAD))]
  for lens in lenses:
    lens.parking = parking
  while wanted(params):
    time.sleep(.2)
    sm.update(0)
    now = time.monotonic()
    if not sm.valid['deviceState'] or not budget.available(sm['deviceState'].cpuUsagePercent, sm.logMonoTime['deviceState'] * 1e-9, now):
      continue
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
