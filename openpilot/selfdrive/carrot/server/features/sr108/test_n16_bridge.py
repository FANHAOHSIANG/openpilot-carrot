"""Real SR matcher, synthetic GPS, private memory slots and the actual JetLink N16 input packer."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
import json
import time
import unittest
from unittest.mock import patch

import numpy as np

from openpilot.selfdrive.modeld.jetlink.model import JoiningModel
from openpilot.selfdrive.navigation import sr_noo as sr
from openpilot.selfdrive.navigation.renderer import MapRenderer
from jetlink import deferred_map, output_projection
from .automatic import AutoCheck
from .guidance import Feed, Plan
from .live import Observer, Fix
from .noo import n16_spec
from .noo_replay import CachedRoads
from .test_noo import fixture, road_file
from .test_guidance import sample


class Bus(dict):
  pass


class N16Bridge(unittest.TestCase):
  def setUp(self):
    tmp = TemporaryDirectory()
    self.addCleanup(tmp.cleanup)
    self.root = Path(tmp.name)
    self.slot = self.root/'private/n16'
    road_file(self.root)
    self.obs = Observer(MapRenderer(CachedRoads(self.root)))
    self.now = time.monotonic()
    self.plan = Plan(fixture())
    self.owner = object()
    self.feed = Feed(lambda: self.now)
    self.auto = AutoCheck(self.feed)
    self.auto.instance = self.plan.token
    self.rx = sr.Receiver(self.slot)
    self.addCleanup(self.rx.close)
    self.auto.sender = sr.Sender(self.slot)
    self.addCleanup(self.auto.sender.close)
    self.n = 0
    self.sm = Bus(carrotMan=NS(externalRouteActive=False, externalNavigationActive=False, vehicleNaviActive=False),
                  carState=NS(canValid=True, canTimeout=False, gearShifter='drive', vEgo=10.),
                  navRoute=NS(coordinates=[]))
    self.sm.alive = self.sm.valid = dict(carrotMan=True, carState=True, navInstructionCarrot=False, navRoute=True)
    self.m = object.__new__(JoiningModel)
    self.m.active, self.m.spec, self.m.sr_input = True, n16_spec(), self.rx
    self.m.prev_desire = np.zeros(8, np.float32)
    self.m.views = {k: np.zeros(shape,np.float32) for k,shape in self.m.spec.packed_shapes.items()}
    self.inputs = {'traffic_convention': np.array([1,0],np.float32), 'action_t': np.array([.2,.3],np.float32),
                   'desire_pulse': np.zeros(8,np.float32)}

  def step(self, advance=True):
    self.n += int(advance)
    self.now += .2
    fraction = self.n / 16
    if advance:
      self.feed.update(self.owner, self.plan, 1, sample(self.n, fraction=fraction))
      self.feed.data['paired'] = True
    data = self.feed.observe(self.obs.token)
    a,b = self.plan.geometry['path'][:2]
    pos = [x+(y-x)*fraction for x,y in zip(a,b)]
    fix = Fix(pos,self.now-.025,3.,90.,10.)
    report, tensors = self.obs.poll(self.feed.observe,lambda:(None,fix),lambda:self.now)
    self.assertEqual(report['status'],'paired')
    item = sr.candidate(report,tensors,data,fix,self.now)
    self.assertTrue(item)
    report.update(at=self.now, deadline=self.feed.deadline, _n16=item)
    with patch.object(time,'monotonic',return_value=self.now):
      self.auto.receive(json.loads(json.dumps(report)))
    self.assertNotIn('_n16', self.auto.latest)
    self.assertNotIn('pixels', json.dumps(self.auto.latest))
    self.image = tensors['nav_map']
    self.dist = item['distance']

  def pack(self, *, eligible=True, prepare=False, inputs=None, stale=False):
    ns = int(self.now*1e9)
    self.sm.logMonoTime = dict.fromkeys(self.sm,ns-int(stale)*250_000_000)
    self.rx.update(self.sm,ns,eligible)
    self.m.set_nav_metadata(None)
    with patch.object(time,'monotonic_ns',return_value=ns):
      self.m._fill_navigation_inputs(inputs or self.inputs, prepare)
    self.assertNotIn('nav_map', self.inputs)
    self.assertNotIn('navigation', self.inputs)
    return self.m.views['navigation'].reshape(-1)

  def empty(self, **kwargs):
    self.assertFalse(self.pack(**kwargs).any())
    self.assertFalse(self.m.views['nav_map'].any())
    self.assertIsNone(self.m.nav_metadata)

  def prime(self):
    self.step()
    self.empty()
    self.step()
    self.empty()
    self.step()
    self.assertEqual(self.pack()[20],1.)

  def test_paired_to_n16(self):
    self.assertEqual(sr.N16, self.m.spec.sha256)
    self.assertTrue(output_projection.eligible(self.m.spec))
    self.prime()
    np.testing.assert_array_equal(self.m.views['nav_map'], self.image)
    self.assertEqual(deferred_map.metadata(self.m.nav_metadata,int(self.now*1e9)), self.m.nav_metadata)
    self.assertAlmostEqual(self.pack()[-1]*100,self.dist-.25,places=3)
    self.now += .2
    self.assertAlmostEqual(self.pack()[-1]*100,self.dist-2.25,places=3)
    self.now += .29
    self.empty()

  def test_duplicate_is_not_a_vote(self):
    self.step()
    self.step(False)
    self.step()
    self.empty()
    self.step()
    self.assertEqual(self.pack()[20],1.)

  def test_stale_or_invalid_car(self):
    self.prime()
    self.empty(stale=True)
    self.empty()
    self.step()
    self.sm['carState'].gearShifter = 'park'
    self.empty()
    self.sm['carState'].gearShifter = 'drive'
    self.step()
    self.sm['carState'].canTimeout = True
    self.empty()

  def test_other_route(self):
    self.prime()
    for key in ('externalRouteActive','externalNavigationActive','vehicleNaviActive'):
      self.step()
      setattr(self.sm['carrotMan'],key,True)
      self.empty()
      setattr(self.sm['carrotMan'],key,False)
      self.empty()
    self.step()
    self.sm['navRoute'].coordinates=[1,2]
    self.empty()
    self.sm['navRoute'].coordinates=[]
    self.step()
    self.sm.valid['navInstructionCarrot']=True
    self.empty()

  def test_native_inputs_never_mix(self):
    self.prime()
    native = np.zeros(47,np.float32)
    native[15]=1
    self.assertEqual(self.pack(inputs=dict(self.inputs,navigation=native))[15],1.)
    self.assertFalse(self.m.views['nav_map'].any())
    self.assertIsNone(self.m.nav_metadata)
    self.empty(inputs=dict(self.inputs,k_navigation=native))

  def test_other_model_fallback_and_dropped_frame(self):
    self.prime()
    self.empty(prepare=True)
    self.m.spec=NS(sha256='other')
    self.empty()
    self.m.spec=n16_spec()
    self.m.active=False
    self.empty()
    self.m.active=True
    self.empty(eligible=False)
    self.empty()

  def test_cancel_discards_before_timeout(self):
    self.prime()
    self.feed.release(self.owner)
    self.auto.changed()
    self.empty()

  def test_turn_switch_discards(self):
    self.prime()
    self.feed.update(self.owner,self.plan,1,sample(4,segment=3,fraction=0.))
    self.feed.data['paired']=True
    self.auto.changed()
    self.empty()

  def test_replan(self):
    self.prime()
    self.feed.update(self.owner,self.plan,1,sample(4,state='replanning'))
    self.auto.changed()
    self.empty()

  def test_new_route_with_same_maneuver(self):
    self.prime()
    self.feed.update(self.owner,Plan(fixture()),2,sample(1,2))
    self.feed.data['paired']=True
    self.auto.changed()
    self.empty()

  def test_reject_unpaired(self):
    self.prime()
    self.feed.data['paired']=False
    self.auto.changed()
    self.empty()

  def test_missing_map_and_malformed_payload(self):
    self.prime()
    self.auto.receive({'status':'command_only'})
    self.empty()
    self.assertTrue(self.auto.sender._send(b'invalid'))
    self.empty()

  def test_expired_route(self):
    self.prime()
    self.now += 2.01
    self.auto.changed()
    self.empty()

  def test_opt_in_only(self):
    with patch.object(sr,'enabled',return_value=False):
      self.assertIsNone(sr.open_receiver())
    self.assertIsNone(sr.candidate({'status':'command_only'}, {}, {},None,self.now))

  def test_two_successive_right_exits_do_not_mix(self):
    plan = fixture()
    plan['steps'][2].update(type='off ramp', modifier='slight right')
    self.plan = Plan(plan)
    self.auto.instance = self.plan.token
    self.prime()
    self.feed.update(self.owner,self.plan,1,sample(4,segment=3,fraction=0.))
    self.feed.data['paired']=True
    self.assertEqual(self.feed.data['navInstructionCarrot']['maneuverType'],'off ramp')
    self.auto.changed()
    self.empty()
    self.assertEqual(self.auto.sender.good,0)

  def test_gap_before_activation_clears_votes(self):
    self.step()
    self.step()
    self.assertEqual(self.auto.sender.good,2)
    self.feed.update(self.owner,self.plan,1,sample(3,state='waiting'))
    self.auto.changed()
    self.assertEqual(self.auto.sender.good,0)
    self.n = 3
    self.step()
    self.empty()

  def test_snapshot_requires_private_storage(self):
    self.prime()
    self.slot.chmod(0o644)
    self.empty()
    self.slot.parent.chmod(0o755)
    with self.assertRaises(PermissionError):
      sr.Receiver(self.slot)

  def test_invalid_fix_does_not_revive_old_map(self):
    self.prime()
    report = self.auto.latest
    for seconds, accuracy in ((.5, 1.), (-.1, 2.), (.1, 5.1)):
      fix = Fix([],self.now-seconds,accuracy,90.,10.)
      self.assertIsNone(sr.candidate(report, {}, self.feed.snapshot(), fix, self.now))
    self.auto.receive(dict(report, _n16=None))
    self.empty()
