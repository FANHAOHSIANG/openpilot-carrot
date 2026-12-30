"""Drive the production join and badge paths without a camera, USB or GPU."""
from concurrent.futures import Future
import json
from types import SimpleNamespace as NS

import pytest

from openpilot.common import jetlink_status as hud
from openpilot.common.jetlink_display import localize_jetlink_display
from openpilot.selfdrive.modeld.jetlink import model
from test_hotplug_resources import joining_model


class Messages(dict):
  pass


@pytest.fixture
def rig(monkeypatch, tmp_path):
  m = joining_model(monkeypatch)
  m.warp, m.phase_enabled, m.required_sha = None, False, model.SPEC.sha256
  flags = NS(enabled=False, latActive=False, longActive=False, active=False)
  sm = Messages(carState=NS(gearShifter='park', standstill=True, vEgo=0., steeringPressed=False),
                deviceState=NS(memoryUsagePercent=70), carControl=flags, selfdriveState=flags)
  sm.valid = dict.fromkeys(sm, True)
  sm.alive = dict.fromkeys(sm, True)
  peer = dict(protocol=3, backend='ort', device='ane-both-Apple_M4')
  link = dict(state='ready', peer=peer, sha256=m.required_sha, telemetry={'loaded': m.required_sha})
  r = NS(m=m, sm=sm, flags=flags, cs=sm['carState'], link=link, workers=[], now=100., host_age=.1, frame=0)
  monkeypatch.setattr(model.time, 'monotonic', lambda: r.now)
  monkeypatch.setattr(model, 'state', lambda: link.copy())
  monkeypatch.setattr(model, 'MODEL_STATUS', tmp_path / 'model.json')
  monkeypatch.setattr(hud, 'MODEL_STATUS', model.MODEL_STATUS)
  monkeypatch.setattr(hud, 'LINK_STATUS', tmp_path / 'link.json')

  def worker(*args, **kwargs):
    future = Future()
    r.workers.append(future)
    return NS(future=future, close=future.cancel, cache_status='hit')

  def step(count=1):
    for _ in range(count):
      r.now = 100. + r.frame / 20
      r.frame += 1
      sm.recv_time = dict.fromkeys(sm, r.now - .01)
      link.update(updated=r.now, telemetry_updated=r.now - r.host_age)
      m.update(sm, NS())
      assert m.run({}, {}, {}, False) == 'local'
    return json.loads(model.MODEL_STATUS.read_text())

  def badge():
    hud.LINK_STATUS.write_text(json.dumps(link))
    label, state = hud.badge()
    return localize_jetlink_display(label, 'zh-TW'), state

  monkeypatch.setattr(model, 'WarpPreparation', worker)
  monkeypatch.setattr(model, 'ClientConnection', lambda: pytest.fail('unplanned handshake'))
  r.step, r.badge = step, badge
  return r


def interrupt(r, cause='memory'):
  r.step()
  assert len(r.workers) == 1
  if cause == 'device':
    r.sm.valid['deviceState'] = False
  else:
    r.sm['deviceState'].memoryUsagePercent = 91
  assert r.step(20)['wait_reason'] == cause
  assert r.workers[0].cancelled() and r.m.preparation_failed
  assert r.badge() == ('MAC 等待裝置資料' if cause == 'device' else 'MAC C4 記憶體高 91%', 'loading')
  r.sm.valid['deviceState'] = True
  r.sm['deviceState'].memoryUsagePercent = 70


@pytest.mark.parametrize('cause', ['memory', 'device'])
def test_cooldown_and_fresh_parked_retry(rig, cause):
  interrupt(rig, cause)
  data = rig.step(20)
  assert data['retry_cause'] == cause and data['retry_in_s'] == 29
  assert rig.badge() == ('MAC 記憶體重試 29s' if cause == 'memory' else 'MAC 裝置資料重試 29s', 'loading')
  rig.step(579)
  assert len(rig.workers) == 1
  assert rig.step()['retry_count'] == 1
  assert len(rig.workers) == 2 and rig.badge() == ('MAC 影像重試中', 'loading')


@pytest.mark.parametrize('block,reason', [
  ('drive', 'park'), ('rolling', 'park'), ('enabled', 'controls'), ('active', 'controls'),
  ('latActive', 'controls'), ('longActive', 'controls'), ('invalid', 'vehicle'), ('dead', 'vehicle'),
  ('device', 'device'), ('pressure', 'memory'), ('stale', 'host'), ('different', 'identity'),
])
def test_continuous_safety_checks(rig, block, reason):
  interrupt(rig)
  if block == 'drive':
    rig.cs.gearShifter = 'drive'
  elif block == 'rolling':
    rig.cs.standstill, rig.cs.vEgo, rig.cs.steeringPressed = False, 1., True
  elif block == 'invalid':
    rig.sm.valid['carControl'] = False
  elif block == 'dead':
    rig.sm.alive['selfdriveState'] = False
  elif block == 'device':
    rig.sm.alive['deviceState'] = False
  elif block == 'pressure':
    rig.sm['deviceState'].memoryUsagePercent = 85
  elif block == 'stale':
    rig.host_age = 3.
  elif block == 'different':
    rig.link.update(sha256='other', telemetry={'loaded': 'other'})
  else:
    setattr(rig.flags, block, True)
  assert rig.step(700)['wait_reason'] == reason
  assert len(rig.workers) == 1 and not rig.m.join_allowed


def test_stability_window_restarts_on_a_single_bad_sample(rig):
  interrupt(rig)
  rig.step(599)
  rig.cs.gearShifter = 'drive'
  rig.step()
  rig.cs.gearShifter = 'park'
  rig.step(100)
  assert len(rig.workers) == 1
  rig.step()
  assert len(rig.workers) == 2


def test_cached_report_expiry_rereads_host_without_extending_lease(rig):
  interrupt(rig)
  rig.host_age = 2.8
  rig.step(600)
  assert rig.m.park_retry.running
  rig.host_age = .1
  rig.step(8)
  assert rig.m.park_retry.running and not rig.workers[-1].cancelled()
  rig.host_age = 3.
  rig.step(12)
  assert not rig.m.park_retry.running and rig.workers[-1].cancelled()


def test_a_gap_does_not_count_as_parked_time():
  retry = model.ParkedRetry('sha', 'memory', 0.)
  assert retry.check(1., '') == 'cooldown'
  assert retry.check(50., '') == 'cooldown'
  assert retry.remaining == 5 and not retry.running


def test_recheck_during_worker_and_bound_repeated_interruptions(rig):
  interrupt(rig)
  rig.step(600)
  rig.flags.latActive = True
  rig.step()
  assert rig.workers[-1].cancelled()
  rig.flags.latActive = False
  rig.step(601)
  assert len(rig.workers) == 3
  rig.sm['deviceState'].memoryUsagePercent = 93
  rig.step()
  rig.sm['deviceState'].memoryUsagePercent = 70
  assert rig.step(1400)['wait_reason'] == 'limit'
  assert rig.badge() == ('MAC 已達重試上限', 'loading')
  assert len(rig.workers) == 3


def test_pending_handshake_closes_before_join_if_vehicle_moves(rig, monkeypatch):
  interrupt(rig)
  rig.step(600)
  handshake = Future()
  monkeypatch.setattr(model, 'Warp', lambda *a, **kw: NS())
  monkeypatch.setattr(model, 'ClientConnection', lambda: NS(future=handshake, close=handshake.cancel))
  rig.workers[-1].set_result((b'ok', 1.))
  rig.step()
  assert rig.m.connection is not None
  rig.cs.gearShifter, rig.cs.steeringPressed = 'drive', True
  rig.step()
  assert handshake.cancelled() and not rig.m.active


def test_compiler_failure_is_not_a_resource_cancellation(rig):
  interrupt(rig)
  rig.step(600)
  rig.workers[-1].set_exception(ValueError('compile error'))
  rig.step(900)
  assert len(rig.workers) == 2 and rig.m.preparation_failed and rig.m.park_retry is None
  assert rig.badge() == ('MAC 錯誤', 'error')


def test_non_mac_never_gets_new_retry_policy(rig):
  rig.link['peer'] = {'carrot_host': 'jetson'}
  rig.step()
  rig.sm['deviceState'].memoryUsagePercent = 90
  rig.step(20)
  rig.sm['deviceState'].memoryUsagePercent = 65
  rig.step(900)
  assert len(rig.workers) == 1 and rig.m.preparation_failed and rig.m.park_retry is None


def test_hud_only_uses_known_reasons_and_preserves_active_and_old_status():
  ready = {'state': 'ready'}
  for reason in hud.WAIT_TEXT:
    label = hud.preparation_text(ready, {'wait_reason': reason})
    assert localized(label) != 'MAC ' + label
  for reason in ('untrusted', None, []):
    assert localized(hud.preparation_text(ready, {'wait_reason': reason})) == 'MAC 等待模型切換'
  assert hud.preparation_text(ready, {'active': True, 'wait_reason': 'memory'}) == ''
  assert localized(hud.preparation_text(ready, {'warp_preparing': True})) == 'MAC comma 影像準備中'


def localized(label):
  return localize_jetlink_display('MAC ' + label, 'zh-CHT')
