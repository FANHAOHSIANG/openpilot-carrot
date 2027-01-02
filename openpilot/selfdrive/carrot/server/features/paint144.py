"""Sparse calibrated paint observations for SR display only. Never publish to cereal."""
import json
import time
from pathlib import Path

FILE = Path('/dev/shm/carrot-sr-paint144.json')


def recent():
  try:
    with FILE.open() as f:
      stamp, points = json.loads(f.read(4096))
    age = time.monotonic() - stamp
    if 0 <= age < .38 and isinstance(points, list) and len(points) <= 80:
      return [round(age * 1000), points]
  except (OSError, ValueError, TypeError):
    pass
  return None


def sample(frame):
  import numpy as np
  if frame.name != 'road' or frame.inverse is None or not frame.calibration:
    return []
  h, w = frame.image.shape[:2]
  z, x = np.mgrid[6:26:1, -5.5:5.51:.05]
  xyz = np.stack((z, x, np.full_like(x, frame.calibration[-1])))
  uv = np.linalg.inv(frame.inverse) @ xyz.reshape(3, -1)
  if not np.all(np.isfinite(uv)) or uv[2].min() < 1:
    return []
  u, v = np.rint((uv[:2]/uv[2]) * np.array([[w/frame.size[0]], [h/frame.size[1]]])).astype(int).reshape(2,*x.shape)
  valid = (u >= 0) & (v >= 0) & (u < w) & (v < h)
  b,g,r = frame.image[v.clip(0,h-1),u.clip(0,w-1)].astype(np.int16).transpose(2,0,1)
  level = (g*2 + r + b)//4
  peak = np.maximum(np.maximum(r,g),b)
  white = (level > 64) & (peak-np.minimum(np.minimum(r,g),b) < level*.30)
  yellow = (r>82) & (g>58) & (g>b*1.32+8) & (r>g*.90) & (r<g*1.65)
  red = (r>92) & (r>g*1.72) & (r>b*1.6)
  c = np.where(red,3,np.where(yellow,2,np.where(white,1,0)))
  energy = np.where(red,r,level)
  for shift in [-6,6]:
    valid &= (energy > np.roll(energy,shift,axis=1)+25) & np.roll((u>=0)&(u<w),shift,axis=1)
  valid[:,:6]=False
  valid[:,-6:]=False
  c[~valid]=0
  hits=[]
  for i,row in enumerate(c):
    ix=np.flatnonzero(row)
    if not 2<=len(ix)<=32:
      continue
    for group in np.split(ix,np.flatnonzero(np.diff(ix)>1)+1):
      if 2<=len(group)<=6:
        k=group[len(group)//2]
        if np.all(row[group]==row[k]):
          hits.append((int(z[i,k]),round(float(x[i,k])*100),int(row[k])))
  # Suppress isolated reflections. Require agreement on an adjacent depth slice.
  return [p for p in hits if any(q[2]==p[2] and abs(q[0]-p[0])==1 and abs(q[1]-p[1])<45 for q in hits)][:80]
