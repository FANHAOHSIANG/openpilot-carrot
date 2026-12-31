"""Synthetic pixels through the actual C4 worker and paired-SR reader. No CAN or actuation."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

import cv2
import numpy as np

from openpilot.selfdrive.ui.onroad import scene_objects as scene
from . import light_heads131 as detail, scene116
from .test_tracks116 import worker


def sample(items=('red','off','off','right'), vertical=False, size=32, rim=True):
  height,width = ((size*len(items),size) if vertical else (size,size*len(items)))
  image = np.full((height,width,3),12,np.uint8)
  for i,name in enumerate(items):
    x,y = (size//2,(2*i+1)*size//2) if vertical else ((2*i+1)*size//2,size//2)
    if rim:
      cv2.circle(image,(x,y),int(.40*size),(72,72,72),1)
    if name in ('left','right','straight','down'):
      p=np.array([[-9,-3],[0,-3],[0,-9],[9,0],[0,9],[0,3],[-9,3]],np.float32)*size/32
      if name=='left':p[:,0]*=-1
      if name in ('straight','down'):p=p[:,::-1]*[1,-1 if name=='straight' else 1]
      cv2.fillPoly(image,[np.int32(np.rint(p+[x,y]))],(0,250,0))
    elif name!='off':
      cv2.circle(image,(x,y),int(.31*size),{'red':(0,0,250),'yellow':(0,210,250),'green':(0,250,0)}[name],-1)
  return image


def exposure(seq,stamp,roi=None):
  roi=sample() if roi is None else roi
  h,w=roi.shape[:2]
  image=np.zeros((360,640,3),np.uint8)
  image[90:90+h,240:240+w]=roi
  frame=NS(name='road',frame=seq,stamp=stamp,boot_eof=round(stamp*1e9),calibration=(.01,0.),image=image,signals=(),mixed_lamp=True)
  return frame,[('traffic light',(240/640,90/360,w/640,h/360))]


class Cases(unittest.TestCase):
  def setUp(self):
    cv2.setNumThreads(1)
    # Deterministic budget in unit tests. Real timers used in the benchmark instead.
    self.enterContext(patch.object(detail.time,'monotonic_ns',return_value=1))

  def test_shapes(self):
    for vertical in (True,False):
      for items in [('red','off','off'),('off','yellow','off'),('off','off','green'),('off','off','straight'),
                    ('red','off','left','off'),('red','off','off','right'),('off','off','straight','right'),
                    ('red','off','off','off'), ('off','off','off','left')]:
        expected=tuple(('green',v) if v in ('left','straight','right') else
                       ('off','off') if v=='off' else (v,'disc') for v in items)
        self.assertEqual(detail._layout(sample(items,vertical)),(not vertical,expected),items)

  def test_reject(self):
    for im in (sample(rim=False),sample(size=12),sample(('red','off','off','green')),sample(('off','off','down')),
               sample(('off','off','off')),sample(('red','off','yellow')),sample(('off','straight','straight')),
               np.zeros((32,150,3),np.uint8),np.full((25,100,3),250,np.uint8)):
      self.assertIsNone(detail._layout(im))
    for gap in (.0,.95):
      d=detail.LampDetail()
      for i,t in enumerate((3.,3.+gap)):
        frame,boxes=exposure(i+1,t);d.observe(frame,boxes,True,t+.05)
      self.assertFalse(getattr(frame,'sr_layout',None))
    for reason in ['same','duplicate','suspend','busy','slow','jump','lost','changed','other']:
      d=detail.LampDetail()
      f,boxes=exposure(10,1.);d.observe(f,boxes,True,1.04)
      f,boxes=exposure(11,1.3, sample(('red','off','off','left')) if reason=='changed' else None)
      if reason=='same':f.frame=10
      if reason=='duplicate':boxes*=2
      if reason=='suspend':f.boot_eof+=300000000
      if reason=='jump':f.calibration=(.04,0.)
      if reason=='lost':boxes=[]
      if reason=='other':f.name='wide'
      d.observe(f,boxes,reason!='busy',1.47 if reason=='slow' else 1.34)
      self.assertFalse(getattr(f,'sr_layout',None),reason)

  def test_cpu_cooldown(self):
    d=detail.LampDetail()
    with patch.object(detail.time,'monotonic_ns',side_effect=[1,5000001]):
      for n in (10,11):
        f,boxes=exposure(n,n/3);d.observe(f,boxes,True,f.stamp+.03)
    self.assertEqual((d.stats['headRuns'],d.stats['headHolds']),(1,1))
    self.assertIsNone(d.prev)

  def test_pipeline(self):
    d=detail.LampDetail()
    for n,t in [(10,30.),(11,30.3)]:
      f,boxes=exposure(n,t)
      detector=worker.CockpitDetector(NS(detect=lambda im:boxes))
      detector.detail=d;detector.spare=True
      with patch.object(worker.time,'monotonic',return_value=t+.03):
        self.assertEqual(detector.detect_frame(f),[])
      self.assertTrue(f.mixed_lamp)
      packet=dict(eof=f.boot_eof,bootEof=f.boot_eof,sources={'road':[n,f.boot_eof]},mixedLamp=True,objects=[],unplaced={})
      d.attach(packet,[f])
      self.assertEqual(n==11,'srHead131' in packet)
    for changes in (dict(srLamp='conflict'),dict(srNight='green'),dict(sources={'road':[10,f.boot_eof]})):
      p=dict(packet,**changes);p.pop('srHead131');d.attach(p,[f]);self.assertNotIn('srHead131',p)
    p=dict(packet);p.pop('srHead131');p['sources']={'road':[n,f.boot_eof],'wide':[30,f.boot_eof]}
    d.attach(p,[f,NS(name='wide',signal_count=1)]);self.assertNotIn('srHead131',p)
    with TemporaryDirectory() as tmp, patch.object(scene,'PACKET',Path(tmp)/'objects'),patch.object(scene,'camera_clock',return_value=30.36):
      worker.publish(scene.PACKET,packet)
      legacy=scene116.observations(30.36,False)
      self.assertGreater(legacy['mixedMs'],0)
      self.assertNotIn('signalHead131',legacy)
      sr=scene116.observations(30.36,False,detailed=True)
      self.assertIn('signalHead131',sr)
      self.assertNotIn('mixedMs',sr)
      self.assertEqual(sr['lamps'],[])
      self.assertEqual(sr['signalHead131']['bulbs'][3],['green','right',True])
      self.assertTrue(280<=sr['lampMs']<=291)
      self.assertNotIn('signalHead131',scene116.observations(30.66,False,detailed=True))
      with patch.object(scene,'camera_clock',return_value=32.):
        self.assertNotIn('signalHead131',scene116.observations(30.36,False,detailed=True))
      worker.publish(scene.PACKET,dict(packet,srLamp='conflict'))
      self.assertNotIn('signalHead131',scene116.observations(30.36,False,detailed=True))

  def test_colour_only_green_cannot_replace_an_arrow(self):
    colour_only = ([],500,[(0,0,0,True,'green',.85)],300,('road',))
    with patch.object(scene,'cockpit_classifications',return_value=colour_only):
      self.assertTrue(scene116.observations(30.,False)['lamps'])
      self.assertFalse(scene116.observations(30.,False,detailed=True)['lamps'])

  def test_detail_is_opt_in_and_expires(self):
    with TemporaryDirectory() as tmp, patch.object(worker,'DETAIL',Path(tmp)/'view'):
      view = worker.Vision()
      with patch.object(worker.time,'monotonic',return_value=5.):
        view.request_heads(NS(get_bool=lambda k:False))
        self.assertFalse(worker.active(worker.DETAIL))
        view.request_heads(NS(get_bool=lambda k:k!='IsOffroad'))
        self.assertTrue(worker.active(worker.DETAIL))
      with patch.object(worker.time,'monotonic',return_value=9.):
        self.assertFalse(worker.active(worker.DETAIL))

  def test_small_raw_head_from_live_lens(self):
    # The real CPU worker uses Lens without subtypes. A 24 px head would
    # shrink below the 16 px minimum in the normal 640 px wide preview.
    h,w=760,1344
    bgr=np.zeros((h,w,3),np.uint8)
    bgr[120:144,620:716] = sample(size=24)
    raw=cv2.cvtColor(bgr,cv2.COLOR_BGR2YUV_I420).ravel()
    data=raw[:h*w].tobytes()+np.stack(np.split(raw[h*w:],2),axis=1).tobytes()
    buf=NS(data=data,height=h,width=w,stride=w,uv_offset=w*h)
    boxes=[('traffic light',(620/w,120/h,96/w,24/h))]
    client=NS(is_connected=lambda:True,recv=lambda timeout_ms:buf)
    class State(dict):
      valid={'carState':False}
      def update(self,timeout):
        pass
    sm=State(carState=None,livePose=None)
    lens=scene.Lens('road',client,signals=True)
    lens.sr_detail=d=detail.LampDetail()
    with patch.object(scene,'camera_geometry',return_value=(None,(),0.)):
      for seq in range(3):
        now=1.+seq*.25
        buf.frame_id=client.frame_id=seq+1
        client.timestamp_eof=round(now*1e9)
        with patch.object(scene,'camera_clock',return_value=now+.01),patch.object(worker.time,'monotonic',return_value=now+.01):
          f=lens.capture(sm,NS(invalidate=lambda:None))
          self.assertIsNone(f.source)
          if seq:
            self.assertLessEqual(sum(a.nbytes for a in d.patch[-2:]),73728)
            self.assertEqual(d.patch[0],f.frame)
          d.observe(f,boxes,True,now+.05)
          self.assertIsNone(d.patch)
          self.assertEqual(seq==2,bool(f.sr_layout))
      self.assertEqual(f.sr_layout[1][3],('green','right'))
      buf.frame_id+=1
      d.capture(buf,42,client.timestamp_eof,now+.25)
      self.assertIsNone(d.patch)

  def test_paired_viewer_only(self):
    params=NS(get_bool=lambda key:key in ('CarrotVisionEnabled','IsOnroad'))
    viewer=worker.Vision()
    app={'params':params,'cockpit_vision':viewer}
    req=dict(scene=True,visionMode='c4',lampDetail131=True)
    head={'v':2,'horizontal':True,'verified':True,'bulbs':[['red','disc',True],['off','off',False],['off','off',False]]}
    with TemporaryDirectory() as tmp, patch.object(worker,'DETAIL',Path(tmp)/'view'), \
         patch.object(viewer,'watch'), patch.object(viewer,'diagnostics',return_value={'headRuns':17}), \
         patch.object(scene,'PACKET',Path(tmp)/'objects'), patch.object(scene,'camera_clock',return_value=10.1), \
         patch.object(worker.time,'monotonic',return_value=10.1):
      worker.publish(scene.PACKET,dict(eof=10**10,bootEof=10**10,objects=[],unplaced={},srHead131=head,sources={'road':[7,10**10]}))
      for change in [dict(lampDetail131=False),dict(lampDetail131=1),dict(visionMode='android'),dict(scene=False),
                     dict(visionMode='auto',macProbe130=True)]:
        self.assertNotIn('signalHead131',scene116.snapshot(app,dict(req,**change)))
        self.assertFalse(worker.active(worker.DETAIL))
      resp=scene116.snapshot(app,req)
      self.assertEqual(resp['signalHead131'],head)
      self.assertTrue(worker.active(worker.DETAIL))
      self.assertEqual(resp['visionHealth']['headRuns'],17)
