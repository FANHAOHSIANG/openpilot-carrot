"""Optional CPU-only C3X/C4 image classifications. No vehicle messages, geometry, or GPU ownership."""
import json
import math
from collections import deque
from pathlib import Path
import time

from openpilot.selfdrive.ui.onroad.scene_approach import Expansion, KINDS, candidates

PACKET = Path('/dev/shm/carrot-yolo-preview.json')
LABELS = ('person', 'motorcycle', 'bicycle')
TTL = .65
MAX_PACKET_BYTES = 8192
LIVE_KINDS = (*KINDS, 'traffic light')


def live_boxes(boxes):
  """Source-image edges in ten-thousandths, independent of ground contact or expansion."""
  rows = []
  for kind, box in boxes:
    if kind not in LIVE_KINDS or len(box) != 4 or not all(map(math.isfinite, box)):
      continue
    x, y, w, h = map(float, box)
    left, top, right, bottom = (round(min(1., max(0., v)) * 10000) for v in (x, y, x+w, y+h))
    if left < right and top < bottom:
      rows.append([kind, left, top, right, bottom])
    if len(rows) == 24:
      break
  return rows


def external(model):
  return str(model.visionCompute) == 'usbGpu' and str(model.actionModelSource) == 'usbGpu'


def healthy(sm, now):
  for service, limit in (('modelV2', .15), ('deviceState', 1.5), ('carState', .25)):
    if not (sm.valid[service] and sm.alive[service] and 0 <= now-sm.logMonoTime[service]*1e-9 < limit):
      return False
  model, device, car = sm['modelV2'], sm['deviceState'], sm['carState']
  return (car.canValid and not car.canTimeout and device.started and str(device.thermalStatus) == 'green'
          and 0 < device.memoryUsagePercent < 85 and external(model)
          and 0 < model.modelExecutionTime <= .035 and model.frameDropPerc == 0)


def headroom(sm, cores, now):
  usage = sm['deviceState'].cpuUsagePercent
  if not (healthy(sm, now) and cores and min(cores) >= 0 and max(cores) < len(usage) and all(0 <= usage[c] <= 100 for c in cores)):
    return 0
  return sum(100-usage[c] for c in cores)


def available(sm, cores, now):
  return headroom(sm, cores, now) >= 150


def project_observations(items, lens, calibration, geometry):
  if geometry is None or not calibration:
    return []
  from openpilot.selfdrive.ui.onroad.scene_objects import project
  size, inverse, focal = geometry
  if inverse is None or not .5 <= calibration[-1] <= 3 or not 0 < focal < math.inf:
    return []
  points = []
  for kind, box in items:
    x, y, w, h = box
    if lens == 'wide' and math.hypot((x+w/2-.5)*size[0], (y+h-.5)*size[1]) > .6*focal:
      continue
    point = project(box, size, inverse, calibration[-1])
    if point is not None:
      points.append((kind, *point))
  return points


def read_preview(now, boot):
  try:
    with PACKET.open('rb') as src:
      row = json.loads(src.read(MAX_PACKET_BYTES))
    if (row['lens'] in ('road', 'wide') and 0 <= now-row['stamp'] < TTL and 0 <= boot-row['eof']*1e-9 < TTL
        and isinstance(row['labels'], list)):
      return tuple(k for k in LABELS if k in row['labels'])
  except (OSError, ValueError, KeyError, TypeError):
    pass
  return None


def yolo_signal(now, boot):
  """Presence and housing orientation only. A 2-D box supplies neither depth nor colour."""
  try:
    with PACKET.open('rb') as src:
      row = json.loads(src.read(MAX_PACKET_BYTES))
    age, exposure = now-row['stamp'], boot-row['eof']*1e-9
    if row['lens'] not in ('road', 'wide') or not (0 <= age < TTL and 0 <= exposure < TTL):
      return None
    width, height = row['imageSize']
    if not (0 < width <= 8192 and 0 < height <= 8192):
      return None
    boxes = row['imageBoxes'] if row['lens'] == 'road' else row.get('wideSignals', [])
    for kind, lft, top, right, bottom in boxes[:24]:
      if kind == 'traffic light' and 0 <= lft < right <= 10000 and 0 <= top < bottom <= 10000:
        return (right-lft)*width > (bottom-top)*height, TTL-max(age, exposure)
  except (OSError, ValueError, KeyError, TypeError, OverflowError):
    pass
  return None
