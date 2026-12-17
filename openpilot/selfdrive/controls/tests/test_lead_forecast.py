from types import SimpleNamespace as NS
from pathlib import Path

import numpy as np
import pytest

from openpilot.selfdrive.controls.lib.lead_forecast import LeadForecastHistory, fuse_lead_trajectory


def scene():
  lead = NS(x=[31.52], y=[-.1], v=[14.], a=[-1., 0., 1., 1., 1., 1.], t=[0., 2., 4., 6., 8., 10.], prob=.95)
  track = NS(status=True, radar=True, modelProb=.9, dRel=30., yRel=.1, vLead=14.)
  return NS(leadsV3=[lead]), NS(mdMonoTime=1_000_000_000, leadOne=track)


def test_asynchronous_radar_uses_its_original_frame():
  history = LeadForecastHistory()
  model, radar = scene()
  stamp = radar.mdMonoTime
  first = history.update(model, stamp, radar, stamp, True)
  later, _ = scene()
  later.leadsV3[0].a = [-3.] * 6
  np.testing.assert_equal(history.update(later, stamp+50_000_000, radar, stamp+60_000_000, True), first)
  radar.mdMonoTime += 50_000_000
  np.testing.assert_equal(history.update(later, radar.mdMonoTime, radar, radar.mdMonoTime, True), [-3.]*6)
  assert history.update(later, radar.mdMonoTime, radar, radar.mdMonoTime+210_000_000, True) is None
  assert not history.frames


@pytest.mark.parametrize('field,value', [('radar', False), ('status', False), ('modelProb', .5), ('dRel', 10.), ('yRel', 3.), ('vLead', 25.)])
def test_unmatched_radar_uses_original_plan(field, value):
  model, radar = scene()
  setattr(radar.leadOne, field, value)
  assert LeadForecastHistory().update(model, radar.mdMonoTime, radar, radar.mdMonoTime, True) is None


@pytest.mark.parametrize('field,value', [('a', [np.nan]*6), ('a', []), ('t', [0., 1., 2.]), ('prob', .4)])
def test_invalid_prediction(field, value):
  model, radar = scene()
  setattr(model.leadsV3[0], field, value)
  assert LeadForecastHistory().update(model, radar.mdMonoTime, radar, radar.mdMonoTime, True) is None


def test_radar_braking_fallback_and_clear_gap():
  t = 10. * (np.arange(13)/12.)**2
  dt = np.diff(t, prepend=0.)
  speed = np.clip(15. + np.cumsum(dt * -3. * np.exp(-t*t/2.)), 0., None)
  for gap in (9., 160.):
    radar = np.column_stack((gap + np.cumsum(dt * speed), speed))
    fused = fuse_lead_trajectory(radar, [2.]*6, -3., 1., 25., t, dt, -3.5, 2.5, 6.)
    if gap == 9.:
      np.testing.assert_allclose(fused, radar)
    else:
      assert fused[-1, 0] > radar[-1, 0]
    np.testing.assert_array_equal(fused[0], radar[0])


def test_carrot_mpc_consumes_the_matched_forecast():
  from openpilot.selfdrive.controls.tests.test_longitudinal_gap_recovery import load_mpc_update
  mpc = load_mpc_update(Path(__file__).resolve().parents[1] / 'lib/longitudinal_mpc_lib/long_mpc.py')()
  mpc.set_cur_state(18., 0.)
  model, radar = scene()
  radar.leadOne.aLeadK, radar.leadOne.aLeadTau = -1., 1.5
  prediction = LeadForecastHistory().update(model, radar.mdMonoTime, radar, radar.mdMonoTime, True)
  plain, _ = mpc.process_lead(radar.leadOne)
  fused, _ = mpc.process_lead(radar.leadOne, prediction)
  assert fused[-1, 0] > plain[-1, 0]
