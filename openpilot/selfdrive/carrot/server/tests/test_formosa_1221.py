"""Check the cockpit against the actual 1221 schema, HTTP server and old HUD codec."""
import asyncio
import json
import time
from types import SimpleNamespace

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
from openpilot.cereal import messaging
from openpilot.selfdrive.carrot.realtime import compact_state, cockpit_state
from openpilot.selfdrive.carrot.realtime.transports.raw_ws import RawWsHub
from openpilot.selfdrive.carrot.server.features import cockpit_navigation, cockpit_vision, navigation, static, ws
from openpilot.selfdrive.navd.navd import cockpit_destination
from openpilot.selfdrive.ui.driving_intent import SERVICES


def test_cockpit_and_hud_encode_independent_packets(monkeypatch):
  hub = RawWsHub(messaging)
  hud, cockpit = object(), object()
  hub._ws_modes = {hud: 'compact', cockpit: 'cockpit'}
  for name in ('carState', 'carControl', 'selfdriveState', 'carrotMan', 'modelV2', 'radarState',
               'deviceState', 'liveParameters', 'livePose', 'liveCalibration'):
    actual = {}
    monkeypatch.setattr(hub, '_queue_wire_payload', lambda service, client, data: actual.update({client: data}))
    assert hub.is_compact_service(name)
    msg = messaging.new_message(name, valid=True)
    if name == 'carState':
      msg.carState.vEgo = 20.
    hub._broadcast_payload(name, msg.to_bytes(), {hud, cockpit})
    assert actual[hud] == compact_state.encode_carrot_state_frame(name, getattr(msg, name), 1)
    assert actual[cockpit] == cockpit_state.encode_carrot_state_frame(name, getattr(msg, name), 1)


def test_fresh_and_stale_1221_telemetry():
  sm = messaging.SubMaster([*SERVICES, 'radarState', 'wideRoadCameraState'])
  sm.update = lambda dt: None
  for key in sm.valid:
    sm.valid[key] = sm.alive[key] = sm.seen[key] = True
    sm.logMonoTime[key] = time.monotonic_ns()
    sm.recv_time[key] = time.monotonic()
  msg = messaging.new_message('carState', valid=True)
  msg.carState.canValid = True
  msg.carState.vEgo = 10.
  msg.carState.vCruise = 70.
  msg.carState.gearShifter = 'drive'
  sm.data['carState'] = msg.carState
  state = {'scene_sm': sm}
  view = ws._scene_status(state)
  assert view['speedKph'] == 36 and view['cruiseKph'] == 70
  sm.logMonoTime['carState'] -= 3_000_000_000
  assert ws._scene_status(state)['speedKph'] is None


def test_navigation_source_and_camera_permission():
  assert not cockpit_destination({'NavDestination': '{}'}, {})
  assert not cockpit_destination({'NavDestination': 'invalid'}, {})
  explicit = {'NavDestination': json.dumps({'formosa_offline': True})}
  assert cockpit_destination(explicit, {})
  assert not cockpit_destination(explicit, {'NavDestinationTemporary': 'other'})
  for flags in (set(), {'IsOnroad'}, {'CarrotVisionEnabled'}, {'CarrotVisionEnabled', 'IsOnroad', 'IsOffroad'}):
    assert not cockpit_vision.allowed(SimpleNamespace(get_bool=flags.__contains__))
  assert cockpit_vision.allowed(SimpleNamespace(get_bool={'IsOnroad', 'CarrotVisionEnabled'}.__contains__))


def test_both_navigation_stacks_and_cockpit_pages(monkeypatch):
  monkeypatch.setattr(cockpit_navigation.places, 'installed', lambda: None)
  async def run():
    app = web.Application()
    static.register(app)
    navigation.register(app)
    cockpit_navigation.register(app)
    async with TestClient(TestServer(app)) as client:
      for page, asset in [('/cockpit', '/js/generated/cab.js'), ('/cockpit?classic=1', '/js/generated/cockpit.js'),
                          ('/cockpit/navigation', 'navigator.js'), ('/navigation', 'navigation_map.js')]:
        response = await client.get(page)
        assert response.status == 200 and asset in await response.text()
      assert (await client.get('/api/navigation/search?q=Taipei')).status == 410
      response = await client.get('/api/cockpit/navigation/search?q=Taipei')
      assert response.status == 409 and (await response.json())['code'] == 'no_data'
  asyncio.run(run())
