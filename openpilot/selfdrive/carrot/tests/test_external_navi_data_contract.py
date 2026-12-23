"""Offline-only cross-source navigation data contract checks.

No vehicle, process, CAN, sockets, Params writes, or actuator requests.
"""
from openpilot.selfdrive.carrot.carrot_navi_control import parse_carrot_navi_control
from openpilot.selfdrive.navigation.source import RouteSource


def _meta(sequence=1, present=True):
  return {"present": present, "sequence": sequence}


def _points(n=2):
  return [{"latitude": 25.0 + i * .0001, "longitude": 121.0} for i in range(n)]


def _message(**overrides):
  data = {
    "schemaVersion": 1, "connected": True, "sessionId": "offline-session",
    "speed": {"meta": _meta(), "roadLimitValid": True, "roadLimitKph": 60,
              "sdiPresent": True, "sdiType": 1, "sdiSpeedLimitKph": 50, "sdiDistanceM": 420,
              "secondarySdiPresent": True, "secondarySdiType": 22, "secondarySdiDistanceM": 180,
              "sectionPresent": True, "sectionActive": True, "sectionSpeedLimitKph": 60,
              "sectionRemainingDistanceM": 800},
    "guidanceCurrent": {"meta": _meta(), "distanceM": 220, "turnType": 12},
    "guidanceNext": {"meta": _meta(), "distanceM": 500, "turnType": 13},
    "navigationStatus": {"meta": _meta(), "guidanceActive": True},
    "laneCurrent": {"meta": _meta(), "roadCategory": 8},
    "route": {"meta": _meta(), "polyline": _points()},
  }
  data.update(overrides)
  return data


def test_both_navigation_categories_arrive_together():
  data = parse_carrot_navi_control(_message())
  assert data is not None and data.guidance_active
  assert data.current.present and data.current.distance_m == 220
  assert data.next.present and data.next.distance_m == 500
  assert data.speed.road_limit_kph == 60
  assert (data.speed.sdi_type, data.speed.sdi_speed_limit_kph, data.speed.sdi_distance_m) == (1, 50, 420)
  assert (data.speed.secondary_sdi_type, data.speed.secondary_sdi_distance_m) == (22, 180)
  assert data.speed.section_active and data.speed.section_remaining_distance_m == 800
  assert data.road_category == 8 and data.route.present


def test_external_geometry_does_not_mix_with_saved_map_or_stock():
  source = RouteSource()
  source.mapbox = ((24.1, 120.1), (24.2, 120.2))
  source.legacy = ((23.1, 120.3),)
  data = parse_carrot_navi_control(_message())
  assert source.select(True, data, vehicle_navi_active=True) == _points()
  assert source.selected[0] == "external"
  assert source.select(True, data, vehicle_navi_active=True) is None


def test_off_route_removes_distance_events_and_external_geometry_together():
  source = RouteSource()
  source.mapbox = ((24.1, 120.1),)
  assert source.select(True, parse_carrot_navi_control(_message()), True) == _points()
  data = parse_carrot_navi_control(_message(
    navigationStatus={"meta": _meta(2), "guidanceActive": False, "offRoute": True}))
  assert data is not None and data.off_route
  assert not data.current.present and not data.next.present
  assert not data.speed.sdi_present and not data.speed.secondary_sdi_present
  assert not data.speed.section_active
  assert source.select(True, data, True) == []
  assert source.selected == ("external", ())
  # The parser intentionally retains an explicitly valid current road limit.
  assert data.speed.road_limit_kph == 60


def test_connected_without_guidance_stays_external_and_never_invents_route():
  source = RouteSource()
  source.mapbox = ((24.1, 120.1),)
  data = parse_carrot_navi_control(_message(
    speed={"meta": _meta(2, False)}, guidanceCurrent={"meta": _meta(2, False)},
    guidanceNext={"meta": _meta(2, False)}, route={"meta": _meta(2, False)},
    navigationStatus={"meta": _meta(2), "guidanceActive": False}))
  assert data is not None and not data.guidance_active
  assert not data.current.present and not data.next.present and not data.speed.present
  assert source.select(True, data, True) == []
  assert source.selected == ("external", ())


def test_reconnect_without_geometry_cannot_reuse_old_legacy_route():
  source = RouteSource()
  source.legacy = ((23.1, 120.1),)
  assert source.select(True, None, True) == [{"latitude": 23.1, "longitude": 120.1}]
  assert source.select(False, None, True) == []
  assert source.selected == ("vehicle_navi", ())
  assert source.select(True, None, True) == []
  assert source.selected == ("external", ()) and source.legacy == ()


def test_disconnect_and_wrong_schema_do_not_create_a_valid_parsed_input():
  for updates in ({"connected": False}, {"schemaVersion": 2}):
    assert parse_carrot_navi_control(_message(**updates)) is None


def test_route_tombstone_clears_geometry_without_switching_source():
  source = RouteSource()
  assert source.select(True, parse_carrot_navi_control(_message()), True) == _points()
  data = parse_carrot_navi_control(_message(route={"meta": _meta(2, False)}))
  assert source.select(True, data, True) == []
  assert source.selected[0] == "external"


def test_invalid_road_limit_is_absent_and_not_rounded_or_guessed():
  for invalid_limit in (0, 35, 250, 1020, "invalid"):
    data = parse_carrot_navi_control(_message(
      speed={"meta": _meta(2), "roadLimitValid": True, "roadLimitKph": invalid_limit}))
    assert data is not None and data.speed.road_limit_kph is None


def test_invalid_route_geometry_is_absent():
  source = RouteSource()
  data = parse_carrot_navi_control(_message(
    route={"meta": _meta(2), "polyline": [{"latitude": 91, "longitude": 121}]}))
  assert data is not None and not data.route.present
  assert source.select(True, data, True) == []
  assert source.selected == ("external", ())
