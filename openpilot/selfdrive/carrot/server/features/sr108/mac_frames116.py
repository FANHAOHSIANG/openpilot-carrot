"""Display-only ROAD/WIDE snapshots. Run on one low-priority thread, never the web loop."""
from dataclasses import dataclass, field
import os
import threading
import time

from openpilot.selfdrive.ui.onroad import scene_objects as scene
from openpilot.selfdrive.ui.onroad.scene_yolo_preview import project_observations


class Busy(Exception):
  """Vehicle, compute or driving-model telemetry does not allow optional work."""


class Unavailable(Exception):
  """Two fresh calibrated exposures were not available."""


def check_load(sm, cores):
  now = time.monotonic()
  for service, limit in (('modelV2', .15), ('carState', .25), ('deviceState', 1.5)):
    if not (sm.valid[service] and sm.alive[service] and 0 <= now - sm.logMonoTime[service] * 1e-9 < limit):
      raise Busy('telemetry')
  model, car, device = sm['modelV2'], sm['carState'], sm['deviceState']
  usage = device.cpuUsagePercent
  # Both C4 variants report model execution seconds and a filtered drop ratio,
  # not the model backend or a direct Hz counter. Do not use observer poll rate.
  if not (car.canValid and not car.canTimeout and device.started):
    raise Busy('vehicle')
  if str(device.thermalStatus) != 'green':
    raise Busy('heat')
  if not 0 < device.memoryUsagePercent < 85:
    raise Busy('memory')
  if not 0 < model.modelExecutionTime <= .055:
    raise Busy('inference')
  if not 0 <= model.frameDropPerc < .01:
    raise Busy('drops')
  if not 0 <= scene.camera_clock() - model.timestampEof * 1e-9 < .2:
    raise Busy('camera')
  if not (cores and max(cores) < len(usage) and all(0 <= usage[c] <= 100 for c in cores)
          and sum(100 - usage[c] for c in cores) > 50):
    raise Busy('cpu')


def jpeg(frame):
  import cv2
  ok, data = cv2.imencode('.jpg', frame.image, [cv2.IMWRITE_JPEG_QUALITY, 74])
  if not ok or not 0 < data.nbytes <= 100_000:
    raise Unavailable
  return data.tobytes()


@dataclass
class Pair:
  stamp: float
  boot: float
  road: bytes = field(repr=False)
  wide: bytes = field(repr=False)
  frames: tuple = field(repr=False)

  def project(self, road, wide):
    """Only reuse geometry from this ticket. Never pass detections to any publisher."""
    self.road = self.wide = b''
    observations = []
    for f, detections in zip(self.frames, (road, wide), strict=True):
      geometry = f.size, f.inverse, f.focal_length
      points = project_observations(detections, f.name, f.calibration, geometry)
      observations.append((f, [(kind, d, y, None) for kind, d, y in points], {}))
    return [list(row) for row in scene.positioned_objects(scene.combine(observations))]


class Cameras:
  def __init__(self):
    from msgq.visionipc import VisionIpcClient, VisionStreamType
    from openpilot.cereal import messaging

    self.cores = os.sched_getaffinity(0) & {1, 2, 3}
    if not self.cores:
      raise Busy
    if threading.current_thread() is not threading.main_thread():
      # Linux priority and affinity are per thread. Leave web server and modeld alone.
      os.sched_setaffinity(0, self.cores)
      os.setpriority(os.PRIO_PROCESS, 0, max(15, os.getpriority(os.PRIO_PROCESS, 0)))
    self.sm = messaging.SubMaster(['liveCalibration', 'deviceState', 'roadCameraState', 'wideRoadCameraState',
                                   'carState', 'livePose', 'modelV2'])
    self.lenses = [scene.Lens(name, VisionIpcClient('camerad', stream, True))
                   for name, stream in (('road', VisionStreamType.VISION_STREAM_ROAD),
                                        ('wide', VisionStreamType.VISION_STREAM_WIDE_ROAD))]
    self.last_boot = 0

  def capture(self):
    if not self.lenses:
      raise Unavailable
    sm = self.sm
    sm.update(0)
    check_load(sm, self.cores)
    # signal_only requests the 640px preview without occupancy, subtype or parking work.
    # Lens.capture uses conflated buffers and waits at most 8 ms per camera.
    frames = tuple(lens.capture(sm, None, signal_only=True) for lens in self.lenses)
    if any(f is None or f.inverse is None or not f.calibration for f in frames):
      raise Unavailable
    oldest = min(f.boot_eof for f in frames)
    newest = max(f.boot_eof for f in frames)
    stamp = min(f.stamp for f in frames)
    boot = oldest * 1e-9
    if (oldest <= self.last_boot or newest - oldest > 80_000_000
        or not 0 <= scene.camera_clock() - boot < .15 or not 0 <= time.monotonic() - stamp < .15):
      raise Unavailable
    check_load(sm, self.cores)
    road, wide = map(jpeg, frames)
    for lens, f in zip(self.lenses, frames, strict=True):
      f.image = None  # retain only the projection metadata for the one in-flight ticket
      lens.previous_frame = f.frame
    self.last_boot = newest
    return Pair(stamp, boot, road, wide, frames)

  def close(self):
    self.lenses.clear()
    self.sm = None
