"""V-ASM shadow port. Geometry and preprocessing adapted from StarPilot b945d4c021 (MIT)."""
import hashlib
import cv2
import numpy as np

SHA = "00247ede5159dff9a0768c171095711d40f1ee109ac7b5e24adce344fe4ba6f9"
SIDES = ("left", "right")  # physical vehicle sides, including during replay


class Gate:
  """Confirm each side separately. A long confirmation window never extends display life."""
  def __init__(self):
    self.reset()

  def reset(self):
    self.last = [-1,-1]
    self.count = [0,0]
    self.active = [False,False]
    self.positive = [0,0]

  def update(self, ts, scores, horizon=250_000_000):
    for i, value in enumerate(scores):
      if value is None:
        continue
      if ts <= self.last[i] or ts-self.last[i] > min(800_000_000, max(250_000_000, horizon)):
        self.count[i] = self.positive[i] = 0
        self.active[i] = False
      self.last[i] = ts
      self.count[i] = max(0, min(2, self.count[i] + (1 if value >= .85 else -1)))
      if self.count[i] != 1:
        self.active[i] = self.count[i] == 2
      if value >= .85 and self.active[i]:
        self.positive[i] = ts
      elif not self.active[i]:
        self.positive[i] = 0
    return tuple(self.active)


def geometry(config):
  w, h = config['width'], config['height']
  if not all(type(v) is int and 128 <= v <= 4096 and v % 2 == 0 for v in (w, h)):
    raise ValueError("bad dimensions")
  if config['coordinate_space'] != 'physical_sides_raw_dm_v1':
    raise ValueError("physical sides not calibrated")
  regions = []
  centers = []
  for side in SIDES:
    p = np.asarray(config[side], np.float64)
    if (p.ndim != 2 or p.shape[1] != 2 or not 3 <= len(p) <= 64 or
        not np.isfinite(p).all() or (p < 0).any() or (p >= [w, h]).any()):
      raise ValueError("bad window")
    p = p.astype(np.int32)
    x, y, a, b = cv2.boundingRect(p)
    if cv2.contourArea(p) < .003*w*h or a > .55*w:
      raise ValueError("bad window size")
    centers.append((x + a/2) / w)
    x, y = x & ~1, y & ~1
    a, b = min(w-x, (a+1)&~1), min(h-y, (b+1)&~1)
    mask = np.zeros((b, a), np.uint8)
    cv2.fillPoly(mask, [p - np.array([x,y], np.int32)], 255)
    regions.append((x, y, a, b, mask))
  if min(centers) > .4 or max(centers) < .6:
    raise ValueError("need two distinct windows")
  return (w, h), regions


class Detector:
  def __init__(self, model, config):
    self.shape, self.regions = geometry(config)
    if hashlib.sha256(model.read_bytes()).hexdigest() != SHA:
      raise ValueError("unexpected V-ASM weights")
    cv2.setNumThreads(1)
    self.backend = "OpenCV"
    self.net = cv2.dnn.readNetFromONNX(str(model))
    self.net.setPreferableBackend(cv2.dnn.DNN_BACKEND_OPENCV)
    self.net.setPreferableTarget(cv2.dnn.DNN_TARGET_CPU)
    self.predict(np.zeros((256,352,3), np.uint8))

  def predict(self, rgb):
    inp = cv2.resize(rgb, (352,256), interpolation=cv2.INTER_LINEAR)
    blob = (inp.astype(np.float32) / 255.).transpose(2,0,1)[None]
    self.net.setInput(blob)
    out = self.net.forward()
    if out.shape != (1,299,6) or not np.isfinite(out).all():
      raise ValueError("invalid V-ASM output")
    score = float(out[0, np.rint(out[0,:,5]) == 0, 4].max(initial=0.))
    if not 0 <= score <= 1:
      raise ValueError("invalid score")
    return score

  def crops(self, data, width, height, stride, uv_offset, indices):
    if (width,height) != self.shape or stride < width or stride % 2 or uv_offset < height*stride:
      raise ValueError("uncalibrated frame or bad stride")
    raw = np.frombuffer(data, np.uint8)
    yplane = raw[:height*stride].reshape(height,stride)
    uv = raw[uv_offset:uv_offset+height//2*stride].reshape(height//2,stride)
    # Copy both NV12 regions before inference so the VisionIPC ring can advance.
    crops = [(np.vstack((yplane[y:y+h,x:x+w], uv[y//2:(y+h)//2,x:x+w])), mask)
             for x,y,w,h,mask in (self.regions[i] for i in indices)]
    return tuple(cv2.bitwise_and(rgb, rgb, mask=mask)
                 for crop,mask in crops for rgb in [cv2.cvtColor(crop, cv2.COLOR_YUV2RGB_NV12)])

  def scores(self, data, width, height, stride, uv_offset):
    return tuple(self.predict(rgb) for rgb in self.crops(data,width,height,stride,uv_offset,(0,1)))

  def single(self, frame, side):
    return self.predict(self.crops(frame.data,frame.width,frame.height,frame.stride,frame.uv_offset,(side,))[0])

  def pair(self, frame):
    crops = self.crops(frame.data,frame.width,frame.height,frame.stride,frame.uv_offset,(0,1))
    return b''.join(cv2.resize(im,(352,256),interpolation=cv2.INTER_LINEAR).tobytes() for im in crops)
