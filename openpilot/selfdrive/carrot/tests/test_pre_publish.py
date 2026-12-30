"""Synthetic off-device diagnostics. No vehicle messaging, stored GPS or network."""
from types import SimpleNamespace as NS
import importlib.util
import unittest
from unittest.mock import patch
from pathlib import Path
import capnp

from openpilot.selfdrive.carrot import pre_diagnostics as pd
from openpilot.selfdrive.carrot.pre_advisory_guard import PreAdvisoryGuard

C = Path(pd.__file__).resolve().parent
spec = importlib.util.spec_from_file_location('scene116', C/'server/features/sr108/scene116.py')
scene = importlib.util.module_from_spec(spec)
spec.loader.exec_module(scene)
schema_path = C.parents[1]/'cereal'
schema = capnp.load(str(schema_path/'custom.capnp'), imports=[str(schema_path)])


class SM(dict):
  pass


class PublishTest(unittest.TestCase):
  def setUp(self):
    self.man = schema.CarrotMan.new_message(desiredSpeed=76, desiredSource='route')
    self.guard = PreAdvisoryGuard()
    self.sm = SM(carState=NS(vEgo=110/3.6), carControl=NS(longActive=True))
    self.sm.alive = self.sm.valid = dict.fromkeys(self.sm, True)
    self.diag = dict(reason='exit_rate', routeM=400, distanceM=399, targetKph=60, mainKph=110, proposalKph=95,
                     gpsAccDm=30, lateralDm=19, count=3, gapBp=1364, token='private', longitude=121., latitude=24.)
    self.serv = NS(external_navigation_active=False, autoNaviSpeedCtrlMode=2, sr_exit_enabled=True,
                   exit_schedule=NS(guard=self.guard), sr_exit=NS(diag=self.diag, schedule=NS(guard=self.guard)))

  def read(self, speed=250):
    pd.publish_diag(self.serv,self.man,self.sm,speed)
    with schema.CarrotMan.from_bytes(self.man.to_bytes()) as m:
      return pd.read_diag(m)

  def test_cap_loses_to_route(self):
    row = self.read(95.)
    self.assertEqual((row['capKph'],row['desiredKph'],row['selected'],row['targetKph']),(95,76,'route',60))
    self.assertEqual((row['limitBp'],row['gapBp'],row['gpsAccDm'],row['lateralDm']),(2000,1364,30,19))
    self.assertTrue(row['longActive'])
    self.assertFalse({'longitude','latitude','token'} & row.keys())
    self.assertFalse(self.man._has('preHud'))

  def test_unavailable_and_disabled(self):
    self.assertIsNone(pd.read_diag(self.man))
    self.serv.sr_exit_enabled = False
    self.sm.valid['carControl'] = False
    d = self.read()
    self.assertEqual(d['reason'], 'disabled')
    self.assertFalse({'distanceM','capKph','targetKph','longActive','gapBp'} & d.keys())

  def test_first_gap_persists_until_session_reset(self):
    self.guard = self.serv.sr_exit.schedule.guard = PreAdvisoryGuard(percent=17)
    self.guard.admit('a',110.,90.)
    self.guard.admit('a',110.,105.)
    self.diag.update(reason=self.guard.reason,proposalKph=105,gapBp=455)
    d = self.read()
    self.assertEqual((d['reason'],d['gapBp'],d['latchedGapBp']),('session_latched',455,1818))
    self.assertEqual(self.guard.admit('b',110.,91.3),91.3)
    self.assertIsNone(self.guard.rejected_pair)
    self.assertEqual(self.guard.admit('b',110.,91.299),250.)

  def test_retry_reports_progress_only_for_blocked_exit(self):
    for i, proposal in enumerate((80, 90, 90, 90)):
      self.man = schema.CarrotMan.new_message(desiredSpeed=76, desiredSource='route')
      value = self.guard.admit('s', 110, proposal, exit_key=('s', 23), sample=(i, i))
      self.diag.update(reason='exit_rate' if value < 250 else self.guard.reason, proposalKph=proposal)
      row = self.read(value)
      self.assertEqual(row['count'], i)
      self.assertEqual('latchedGapBp' in row, i < 3)
      self.assertEqual('capKph' in row, i == 3)

  def test_external_owner_uses_its_own_policy(self):
    self.serv.external_navigation_active = self.serv.carrot_navi_active = True
    self.serv.carrot_navi_control = NS(speed=NS(pre_adjust_kph=90,road_limit_kph=110))
    self.guard = PreAdvisoryGuard(percent=17)
    self.guard.admit('s',110.,90.)
    self.serv.exit_schedule = NS(reason=self.guard.reason,guard=self.guard,tracker=NS(reason='proposal',count=3,distance=700))
    row = self.read()
    self.assertEqual((row['source'],row['reason'],row['gapBp'],row['distanceM']),('amap','gap_over_limit',1818,700))
    self.assertEqual(row['limitBp'], 1700)
    self.assertNotIn('lateralDm',row)

  def test_stale_and_invalid_cannot_supply_an_old_cap(self):
    self.read(95)
    sm = SM(carrotMan=self.man)
    sm.valid,sm.logMonoTime = {'carrotMan':True}, {'carrotMan':100_000_000_000}
    cached = scene.instruments(sm,100.05)
    app = {'sr_instruments':lambda:cached}
    with patch.object(scene.time, 'monotonic', return_value=100.12):
      result = scene.snapshot(app, {'scene':False})['meters']
      self.assertEqual(result['preDiag']['selected'],'route')
      self.assertNotIn('_diagUntil',result)
      self.assertLessEqual(result['preDiagMs'],230)
    with patch.object(scene.time, 'monotonic', return_value=100.36):
      result = scene.snapshot(app, {'scene':False})['meters']
      self.assertFalse({'preDiag','selected','preHud'} & result.keys())
    self.assertIn('preDiag',cached)
    self.man.preDiag.reason='not-for-export'
    self.assertEqual(scene.instruments(sm,100.1),dict(selected='route'))


if __name__ == '__main__':
  unittest.main()
