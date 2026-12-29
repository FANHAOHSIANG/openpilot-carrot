"""Isolated contracts for the SR-only worker. Fixtures do not measure camera accuracy."""
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
from unittest import TestCase
from unittest.mock import patch

import numpy as np

from openpilot.selfdrive.ui.onroad import scene_objects as scene, scene_occupancy as occ
if __package__ == 'sr108':  # Standalone SR replay, without the vehicle server
  import cockpit_vision as worker
else:
  from .. import cockpit_vision as worker
from . import wide116
from .scene116 import observations
from .tracks116 import DisplayTracks


def frame(name, t, light='', *, x=.01, ego=(0.,0.), bearing=True, number=None):
  signals = []
  if light:
    signals = [('bearing',x,.15,True,light,.17,1.5)] if bearing else [(20.,20*x,4.5,True,light,.17)]
  return NS(name=name, stamp=t, frame=number if number is not None else round(t*20), boot_eof=round(t*1e9),
            ego=ego, signals=signals, inverse=np.eye(3), calibration=(0.,0.,0.,1.5), standstill=False)


class Tracks(TestCase):
  def setUp(self):
    self.tracks = DisplayTracks()

  def packet(self, frames, bikes=()):
    pkt = scene.combine([(f, list(bikes) if not i else [], {}) for i,f in enumerate(frames)])
    self.tracks.annotate(pkt, frames)
    return pkt

  def test_pair_then_handoff_no_colour_transfer(self):
    for t in (20.,20.2):
      row = self.packet([frame('road',t,'green',bearing=False),frame('wide',t-.025,'green')])
    self.assertEqual(row['srLamp'], 'paired')
    single = self.packet([frame('wide',20.4,'unknown')])
    self.assertEqual(single['srLamp'],'handoff')
    with TemporaryDirectory() as d, patch.object(scene, 'PACKET', Path(d)/'p'), patch.object(scene,'camera_clock',return_value=20.41):
      worker.publish(scene.PACKET,single)
      out = observations(20.41,False)
      self.assertEqual(out['lamps'][0][4],'unknown')
      self.assertEqual(out['lampTrack'],'handoff')
      self.assertNotIn('lampTrack', observations(20.85,False))
    self.assertNotIn('srLamp', self.packet([frame('road',20.6)]))

  def test_no_unverified_red_or_green(self):
    now = 12.
    row = self.packet([frame('road',now,'green'),frame('wide',now-.04,'red')])
    self.assertEqual(row['srLamp'],'conflict')
    with TemporaryDirectory() as tmp, patch.object(scene,'PACKET',Path(tmp)/'p'), patch.object(scene,'camera_clock',return_value=now):
      worker.publish(scene.PACKET,row)
      out = observations(now+.01,False)
      self.assertEqual(out['lamps'],[])
      self.assertEqual(out['lampTrack'],'conflict')
      self.assertFalse(observations(now+.39,False)['lamps'])
    gap = self.packet([frame('road',12.5,'green'),frame('wide',12.41,'red')])
    self.assertNotIn('srLamp',gap)
    self.assertEqual(list(gap['sources']),['road'])
    other = self.packet([frame('road',12.7,'green'),frame('wide',12.68,'red',x=.15)])
    self.assertNotIn('srLamp',other)

  def test_duplicate_lights_and_clock_discontinuity(self):
    for t in (17.,17.25):
      a,b = frame('road',t,'red'),frame('wide',t,'red')
      b.signals *= 2
      self.assertNotIn('srLamp',self.packet([a,b]))
    unsynced = frame('road',17.5,'red')
    unsynced.boot_eof += 1_000_000_000
    self.assertNotIn('srLamp',self.packet([unsynced,frame('wide',17.5,'red')]))
    self.assertNotIn('srLamp',self.packet([frame('road',18.,'red'),frame('wide',18.,'red')]))

  def test_motorcycle_both_directions_and_expiry(self):
    for direction in (-1,1):
      self.tracks.reset()
      for i in range(5):
        t=21.+.25*i
        row=self.packet([frame('road',t)], [('motorcycle',12.,direction*(i-2)*.44,None)])
        if i < 3:
          self.assertNotIn('srBikeTrails',row)
      index,velocity,samples=row['srBikeTrails'][0]
      self.assertEqual(index,0)
      self.assertAlmostEqual(velocity,1.76*direction)
      self.assertEqual(samples[-1],[12.,direction*.88])
      with TemporaryDirectory() as d, patch.object(scene, 'PACKET', Path(d)/'p'), patch.object(scene,'camera_clock',return_value=t):
        worker.publish(scene.PACKET,row)
        self.assertIn('bikes',observations(t+.2,False))
        self.assertNotIn('bikes',observations(t+.46,False))
      self.assertNotIn('srBikeTrails',self.packet([frame('wide',t+.25)], [('motorcycle',12.,1.,None)]))

  def test_ego_yaw_stationary_motorcycle(self):
    # A fixed point on the ground moves across the camera during our own turn.
    speed,rate=3.,-.19
    for i in range(6):
      angle=rate*i*.2
      c,s=math.cos(angle),math.sin(angle)
      x=12*c-speed*s/rate
      y=-12*s+speed*(1-c)/rate
      row=self.packet([frame('road',20+i*.2,ego=(speed,rate))],[('motorcycle',x,y,None)])
      self.assertNotIn('srBikeTrails',row)

  def test_overlap_or_invalid_pose_never_creates_trails(self):
    for i in range(6):
      close=[('motorcycle',11.,.34*i+y,None) for y in (0.,.2)]
      self.assertNotIn('srBikeTrails', self.packet([frame('road',22+.2*i)],close))
    self.assertNotIn('srBikeTrails',self.packet([frame('road',23.2,ego=None)],close))


class Wide(TestCase):
  def setUp(self):
    self.size,self.focal=(1344,760),425.25
    self.inverse=np.array([[0.,0.,1.],[1/self.focal,0.,-672/self.focal],[0.,1/self.focal,-380/self.focal]])
    self.crop=(398,276,946,484)
    self.image=np.empty((208,548,3),np.uint8)
    self.image[:,:274]=[0,0,255]
    self.image[:,274:]=[255,0,0]

  def test_sensor_rays_and_native_side_correspondence(self):
    for side in (-1,1):
      image,mat,mask=wide116.side_view(self.image,self.crop,self.size,self.focal,self.inverse,side)
      self.assertEqual(image.shape,(126,224,3))
      self.assertEqual(image[63,112,0 if side==1 else 2],255)
      self.assertEqual(mask.shape,(36,64))
      self.assertTrue(mask.any())
      self.assertFalse(mask[18,32])
      r,c=np.nonzero(mask)
      x,y,d=mat @ np.array([(c+.5)*3.5,(r+.5)*3.5,np.ones(len(r))])
      self.assertTrue(np.all((side*y/x>.27)&(np.hypot(y,d)/x<=.6)))

  def test_obstacle_isolation_step_and_occlusion(self):
    ground=[[8.,3.,0.],[9.,3.3,.05],[11.,5.,.02],[10.,3.,.17]]
    self.assertEqual(wide116.candidates(ground,[]),[(8.,3.,0.),(9.,3.3,.05)])
    self.assertFalse(wide116.candidates(ground,[(6.,2.2,1.2)]))

  def test_live_contract_and_deadline(self):
    now=80.
    with TemporaryDirectory() as d, patch.object(wide116,'WIDE',Path(d)/'w'), patch.object(occ,'PACKET',Path(d)/'r'), \
         patch.object(occ,'camera_clock',return_value=now), patch.object(wide116.time,'monotonic',return_value=now):
      space=wide116.CockpitSpace()
      space.enabled=space.spare=True
      # Model interface fixture. Every visible ray terminates at ground height.
      def grids(image,eof):
        occupied=np.zeros((1,43,36,64))
        free=np.zeros_like(occupied)
        for r in range(25,36):
          depth=1.5/((r+.5-18.)*3.5*.34/112)
          k=round(depth-2.5)
          if 1 <= k < 43:
            occupied[0,k,r,:]=.7
            free[0,:k,r,:]=.9
        return occupied,free
      space.predict=grids
      args=(self.image,self.crop,self.size,self.focal,self.inverse,1.5,now,int(now*1e9),0,1,(5.,0.),(-1,1))
      space.wide_infer(*args)
      data=observations(now+.04,True)
      self.assertTrue(all(any(y*side>0 for x,y in data['wideGround']) for side in (-1,1)))
      self.assertLessEqual(data['wideMs'],360)
      self.assertNotIn('wideGround', observations(now+.04,False))
      self.assertNotIn('wideGround', observations(now+.41,True))
      self.assertFalse(occ.PACKET.exists())
      space.wide_calibration=(0.,)*7
      space.clear_wide()
      space.wide_infer(*args)
      self.assertFalse(wide116.WIDE.exists())

  def test_worker_yields_to_front_or_high_load(self):
    space=wide116.CockpitSpace()
    space.enabled=True
    def run(motion=(1.,0.)):
      space.offer_wide(NS(width=1344,height=760,frame_id=5),51.,51_000_000_000,self.inverse,
                       (0.,)*6+(1.5,),self.focal,lambda *a:self.fail('unexpected resize'),frame_id=5,motion=motion)
    with patch.object(occ,'camera_clock',return_value=51.):
      run()
      space.spare=True
      space.last_calibration=np.empty(10)
      space.next_frame=51.2
      run()
      space.next_frame=54.
      with TemporaryDirectory() as d, patch.object(wide116,'WIDE',Path(d)/'w'):
        run((25.,0.))
        run(None)
      self.assertIsNone(space.pool)
