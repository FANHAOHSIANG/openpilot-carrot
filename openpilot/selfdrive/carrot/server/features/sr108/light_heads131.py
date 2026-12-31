"""Bounded SR display refinement. No actuation or camera client. Never persist pixels."""
import time

import cv2
import numpy as np


def _templates():
  # Distinguish an asymmetric arrow from a glowing circle using the actual silhouette.
  result = []
  for half, tip in ((4, 10), (5, 12), (3, 9)):
    a = np.zeros((24, 24), np.uint8)
    cv2.fillPoly(a, [np.array([(0,12-half),(tip,12-half),(tip,0),(23,12),
                              (tip,23),(tip,11+half),(0,11+half)], np.int32)], 1)
    for turn, name in enumerate(('right','straight','left','down')):
      result.append((name,np.rot90(a, turn).copy()))
  return result


_PATTERNS = _templates()


def _shape(mask, area, w, h):
  if min(h,w) < 7 or max(h,w) > 1.55*min(w,h):
    return None
  density = area / (w*h)
  if .65 <= density <= .93 and max(h,w) <= 1.30*min(h,w):
    # Reject filled rectangles and partial discs.
    center = (w//2, h//2)
    if mask[center[1],center[0]] and sum(int(mask[y,x]) for x in (0,-1) for y in (0,-1)) <= 1:
      return 'disc'
  if min(h,w) < 10 or not .29 <= density <= .635:
    return None
  ink = cv2.resize(mask,(24,24),interpolation=cv2.INTER_NEAREST)
  top = {}
  for name, template in _PATTERNS:
    overlap = cv2.countNonZero(cv2.bitwise_and(ink,template))
    union = cv2.countNonZero(cv2.bitwise_or(ink,template))
    top[name] = max(top.get(name,0.), overlap/max(1,union))
  (best, direction), (next_best, _) = sorted(((v,k) for k,v in top.items()), reverse=True)[:2]
  if direction != 'down' and best >= .70 and best-next_best >= .125:
    return direction
  return None


def _layout(roi):
  """A single complete housing; count by aspect AND a separate rim or lit core per slot."""
  h,w = roi.shape[:2]
  horizontal = w > h
  size,length = min(h,w),max(h,w)
  if size < 16 or size > 64 or length > 256:
    return None
  ratio = length / size
  n = 3 if 2.60 <= ratio <= 3.27 else 4 if 3.54 <= ratio <= 4.44 else 0
  if not n:
    return None
  pitch = length / n
  hue,sat,val = cv2.split(cv2.cvtColor(roi, cv2.COLOR_BGR2HSV))
  if cv2.countNonZero(cv2.inRange(val,0,115)) < .45*h*w:
    return None
  # A continuous bright background or a clipped LED is not evidence of a turn.
  mask = ((sat >= 90) & (val >= 119)).astype(np.uint8)
  num, labels, stats, _ = cv2.connectedComponentsWithStats(mask)
  if num > 18:
    return None
  lit = {}
  for k in range(1,num):
    x,y,a,b,area = map(int,stats[k])
    if area < max(4,.009*size*size):
      continue
    if min(x,y,w-x-a,h-y-b) <= 0 or not .26*size <= min(a,b) <= max(a,b) <= .93*size:
      return None
    u,v = (x+a/2,y+b/2) if horizontal else (y+b/2,x+a/2)
    slot = int(u/pitch)
    if slot in lit or abs(u/pitch-slot-.5) > .19 or abs(v/size-.5) > .21:
      return None
    keep = labels[y:y+b,x:x+a] == k
    tones = hue[y:y+b,x:x+a][keep]
    colors = [(name, int(np.count_nonzero(test))) for name, test in (
      ('red',(tones<=9)|(tones>=171)), ('yellow',(tones>=16)&(tones<=34)), ('green',(tones>=42)&(tones<=97)))]
    hits = [c for c,support in colors if support >= area*.90]
    kind = _shape(keep.astype(np.uint8),area,a,b)
    if len(hits)!=1 or not kind or (kind!='disc' and hits[0]!='green'):
      return None
    lit[slot] = (hits[0],kind)
  if not lit or len(set(lit.values()))!=len(lit) or len(lit)>3:
    return None
  rounds = [c for c,k in lit.values() if k=='disc']
  if len(rounds)>1 or (len(lit)>1 and rounds and rounds!=['red']):
    return None
  # Do not infer four apertures from the box ratio alone. Dark lenses must have
  # separate, nearly circular, closed outlines. Silhouettes stay in camera axes.
  rims = set(lit)
  edges = cv2.Canny(cv2.GaussianBlur(val,(3,3),.8),24,66)
  contours,_ = cv2.findContours(edges,cv2.RETR_LIST,cv2.CHAIN_APPROX_SIMPLE)
  if len(contours)>64:
    return None
  for contour in contours:
    x,y,a,b = cv2.boundingRect(contour)
    if not .47*size<=min(a,b)<=max(a,b)<=.97*size or max(a,b)>min(a,b)*1.35:
      continue
    if not .54 <= cv2.contourArea(contour)/(a*b) <= .88:
      continue
    u,v = (x+a/2,y+b/2) if horizontal else (y+b/2,x+a/2)
    slot = int(u/pitch)
    if abs(u/pitch-slot-.5)<=.17 and abs(v/size-.5)<=.18:
      rims.add(slot)
  if len(rims)!=n:
    return None
  # The shape/colour of an unlit lens cannot be observed. Do not invent it.
  return horizontal,tuple(lit.get(i,('off','off')) for i in range(n))


def _pixels(frame,box,patch=None):
  x,y,w,h = (float(v) for v in box)
  if not (0<x<x+w<1 and 0<y<y+h<1 and y+h/2 < .70):
    return None
  def bounds(width,height):
    return tuple(round(v) for v in (x*width,y*height,(x+w)*width,(y+h)*height))
  src = getattr(frame,'source',None)
  if src is not None and src.frame==frame.frame and src.eof==frame.boot_eof:
    a,b,c,d = (v-v%2 for v in bounds(src.width,src.height))
    if 16<=min(c-a,d-b)<=64 and max(c-a,d-b)<=256:
      # Reuse the existing, immutable CameraPixels snapshot. Read only this rectangle.
      plane = np.frombuffer(src.data,np.uint8,src.height*src.stride).reshape(src.height,src.stride)
      uv = np.frombuffer(src.data,np.uint8,src.height//2*src.stride,src.uv_offset).reshape(src.height//2,src.stride//2,2)
      return cv2.cvtColorTwoPlane(plane[b:d,a:c],uv[b//2:d//2,a//2:c//2],cv2.COLOR_YUV2BGR_NV12)
  if patch is not None:
    seq, eof, width, height, u, v, plane, uv = patch
    if seq == frame.frame and eof == frame.boot_eof and (width,height) == frame.size:
      a,b,c,d = (n-n%2 for n in bounds(width,height))
      a,b,c,d = a-u,b-v,c-u,d-v
      if (0<=a<c<=plane.shape[1] and 0<=b<d<=plane.shape[0]
          and 16<=min(c-a,d-b)<=64 and max(c-a,d-b)<=256):
        return cv2.cvtColorTwoPlane(plane[b:d,a:c],uv[b//2:d//2,a//2:c//2],cv2.COLOR_YUV2BGR_NV12)
  image = frame.image
  a,b,c,d = bounds(image.shape[1],image.shape[0])
  return image[b:d,a:c]


class LampDetail:
  """Two distinct ROAD exposures, no cross-lens merging and no hold on a miss."""
  def __init__(self):
    self.prev = None
    self.resume = self.last = 0.
    self.reset()
    self.stats = dict(headRuns=0,headOK=0,headUs=0,headHolds=0)

  def reset(self):
    self.prev = self.hint = self.patch = None
    self.copy_us = 0

  def capture(self, buf, frame, eof, stamp):
    # Cockpit Lens normally has no CameraPixels. While the IPC buffer is still
    # held, copy ONLY a bounded NV12 neighbourhood of the last proposal.
    # The next detector box must independently locate the lens on this exposure.
    self.patch = None
    self.copy_us = 0
    if self.hint is None or stamp < self.resume or not 0 < stamp-self.last <= .8:
      return
    start = time.monotonic_ns()
    try:
      w,h,stride,offset = buf.width,buf.height,buf.stride,buf.uv_offset
      if not (buf.frame_id == frame and 0 < w <= 2048 and 0 < h <= 1280 and w<=stride<=4096
              and w%2 == h%2 == stride%2 == 0 and offset >= stride*h):
        return
      x,y,s,t = self.hint
      bw,bh = round(s*w),round(t*h)
      if not (12<=min(bw,bh)<=70 and max(bw,bh)<=268):
        return
      cx,cy = round((x+s/2)*w),round((y+t/2)*h)
      rx,ry = (min(cap,round(k*.75)+10) for k,cap in zip((bw,bh), (192,64) if bw>=bh else (64,192)))
      a,b,c,d = (v-v%2 for v in (max(0,cx-rx),max(0,cy-ry),min(w,cx+rx),min(h,cy+ry)))
      plane = np.frombuffer(buf.data,np.uint8,h*stride).reshape(h,stride)
      uv = np.frombuffer(buf.data,np.uint8,h//2*stride,offset).reshape(h//2,stride//2,2)
      patch = (frame,eof,w,h,a,b,plane[b:d,a:c].copy(),uv[b//2:d//2,a//2:c//2].copy())
      if buf.frame_id == frame:
        self.patch = patch
    except Exception:
      self.reset()
      self.resume = time.monotonic()+5.
      self.stats['headHolds'] += 1
    finally:
      self.copy_us = (time.monotonic_ns()-start)//1000
      if self.copy_us>4000:
        self.stats['headUs'] = self.copy_us
        self.stats['headHolds'] += 1
        self.reset()
        self.resume = time.monotonic()+5.

  def observe(self, frame, boxes, allowed, now):
    self.reset_if_late(now)
    if frame.name!='road':
      return
    frame.sr_layout = None
    if not allowed or not 0<=now-frame.stamp<.145 or now<self.resume:
      self.reset()
      return
    lights = [box for kind,box in boxes if kind=='traffic light']
    if len(lights)!=1:
      self.reset()
      return
    start = time.monotonic_ns()
    try:
      self.hint = tuple(lights[0])
      patch, self.patch = self.patch, None
      roi = _pixels(frame,self.hint,patch)
      layout = _layout(roi) if roi is not None else None
      if layout is None:
        self.prev = None
        return
      old = self.prev
      self.prev = (frame.frame,frame.stamp,frame.boot_eof,tuple(lights[0]),layout,frame.calibration)
      if not old or old[4]!=layout or frame.frame<=old[0]:
        return
      dt = frame.stamp-old[1]
      if not .04<=dt<=.8 or abs(dt-(frame.boot_eof-old[2])*1e-9)>.04:
        return
      if len(old[5])!=len(frame.calibration) or any(abs(a-b)>.004 for a,b in zip(old[5],frame.calibration)):
        return
      x,y,w,h = lights[0]
      a,b,c,d = old[3]
      if not (.70<w/c<1.45 and .70<h/d<1.45 and abs(x+w/2-a-c/2)<.36*w and abs(y+h/2-b-d/2)<.50*h):
        return
      frame.sr_layout = layout
    except Exception:
      # A failed optional crop must leave the primary detector untouched.
      self.reset()
      self.resume = now+5.
      self.stats['headHolds']+=1
    finally:
      us = self.copy_us+(time.monotonic_ns()-start)//1000
      self.copy_us = 0
      self.stats.update(headRuns=self.stats['headRuns']+1,headUs=us)
      self.last = now
      if us>4000:
        self.resume = now+5.
        self.stats['headHolds']+=1
        self.reset()
        frame.sr_layout=None

  def reset_if_late(self, now):
    if self.prev and now-self.last>.8:
      self.reset()

  def attach(self, packet, frames):
    road = next((f for f in frames if f.name=='road'),None)
    if not getattr(road,'sr_layout',None) or packet.get('srLamp')=='conflict' or packet.get('srNight'):
      return
    if packet.get('sources',{}).get('road')!=[road.frame,road.boot_eof]:
      return
    horizontal,slots = road.sr_layout
    active = {color for color,_ in slots if color!='off'}
    # A valid red+green exception requires a resolved arrow inside this ONE head.
    # Reject any competing head or unresolved mixed observation in the second lens.
    if packet.get('mixedLamp') and not (getattr(road,'mixed_lamp',False) and {'red','green'}<=active):
      return
    for f in frames:
      if f.name not in packet['sources']:
        continue
      if f.name!='road' and (getattr(f,'mixed_lamp',False) or getattr(f,'signal_count',0)>0 or getattr(f,'signals',())):
        return
      if f.name=='road' and (getattr(f,'signal_count',0)>1 or any(row[4] not in active and row[4]!='unknown' for row in f.signals)):
        return
    packet['srHead131']={'v':2,'horizontal':horizontal,'verified':True,
                         'bulbs':[[color,kind,color!='off'] for color,kind in slots]}
    self.stats['headOK']+=1
