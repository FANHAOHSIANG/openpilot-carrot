"""Small, optional display calibration from the installed camera configuration."""
import math


def lens_data(sm, cameras):
  from openpilot.common.transformations.camera import DEVICE_CAMERAS
  result = {}
  try:
    cal = sm['liveCalibration']
    if not all(sm.valid[k] and sm.alive[k] for k in ('liveCalibration', 'deviceState')):
      return {}
    if str(cal.calStatus) != 'calibrated' or len(cal.height) != 1 or not .5 <= cal.height[0] <= 3.:
      return {}
    device = str(sm['deviceState'].deviceType)
    for name, service in (('road','roadCameraState'), ('wide','wideRoadCameraState')):
      frame = cameras.get(name)
      if not frame or not sm.valid[service] or not sm.alive[service]:
        continue
      sample = sm[service]
      config = DEVICE_CAMERAS.get((device, str(sample.sensor)))
      if config is None or abs(frame['frame'] - sample.frameId) > 5 or abs(frame['capture_time']-sample.timestampEof*1e-9) > .25:
        continue
      lens = config.fcam if name == 'road' else config.ecam
      if (frame['source_width'], frame['source_height']) != (lens.width, lens.height) or lens.focal_length <= 0:
        continue
      angles = list(cal.rpyCalib)
      if name == 'wide':
        angles += list(cal.wideFromDeviceEuler)
      if len(angles) != (3 if name == 'road' else 6) or not all(math.isfinite(x) and abs(x) <= 1. for x in angles):
        continue
      result[name] = [lens.width, lens.height, lens.focal_length, cal.height[0], *angles]
  except (AttributeError, TypeError, ValueError, KeyError, IndexError, OverflowError):
    pass
  return result
