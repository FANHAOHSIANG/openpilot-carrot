"""Offline C4 steering badge tests using the real HUD render methods."""
import ast
from pathlib import Path
import sys
from types import SimpleNamespace as NS
from unittest.mock import Mock

import pytest

from openpilot.selfdrive.ui.steering_source import steering_badge


class Messages(dict):
  def __init__(self):
    super().__init__(controlsState=NS(parallaxSteeringStatusValid=True, parallaxSteeringActive=False,
                                     steeringTargetSource="centering", modelCurveCenteringDelta=-0.0001))
    self.valid = {"controlsState": True}
    self.alive = self.valid.copy()
    self.recv_frame = {"controlsState": 100}
    self.logMonoTime = {"controlsState": 1_000_000_000}


@pytest.mark.parametrize("source,label", [
  ("centering", "V1.5"), ("model", "MODEL"), ("lane", "LANE"), ("parallax", "PX"),
  ("off", "OFF"), ("unknown", "--"), ("future", "--"),
])
def test_source_badge(source, label):
  sm = Messages()
  sm["controlsState"].steeringTargetSource = source
  sm["controlsState"].parallaxSteeringActive = source == "parallax"
  assert steering_badge(sm, 100, 1_200_000_000)[0] == label


@pytest.mark.parametrize("source,active,delta,label", [
  ("parallax", False, 0., "--"), ("off", True, 0., "--"), ("model", True, 0., "--"),
  ("lane", True, 0., "--"), ("centering", True, 0.0001, "--"),
  ("centering", False, 0., "--"), ("centering", False, float("nan"), "--"),
  ("centering", False, float("inf"), "--"), ("centering", False, 0.0001, "V1.5"),
  # The correction can remain nonzero when Parallax takes priority.
  ("parallax", True, -0.0001, "PX"), ("model", False, 0., "MODEL"),
  (65535, False, 0., "--"),
])
def test_badge_from_serialized_controls_state(source, active, delta, label):
  from openpilot.cereal import log

  sm = Messages()
  msg = log.Event.new_message(valid=True, logMonoTime=sm.logMonoTime["controlsState"])
  state = msg.init("controlsState")
  state.parallaxSteeringStatusValid = True
  state.parallaxSteeringActive = active
  state.steeringTargetSource = source
  state.modelCurveCenteringDelta = delta
  with log.Event.from_bytes(msg.to_bytes()) as event:
    sm["controlsState"] = event.controlsState
    assert steering_badge(sm, 100, event.logMonoTime)[0] == label


@pytest.mark.parametrize("field", ["parallaxSteeringActive", "modelCurveCenteringDelta"])
def test_missing_confirmation_is_unknown(field):
  sm = Messages()
  delattr(sm["controlsState"], field)
  assert steering_badge(sm, 100, 1_000_000_000)[0] == "--"


@pytest.mark.parametrize("field,value", [
  ("alive", False), ("valid", False), ("recv_frame", 99),
  ("logMonoTime", 0), ("logMonoTime", 799_999_999), ("logMonoTime", 1_000_000_001),
])
def test_stale_data_is_not_off_or_the_previous_source(field, value):
  sm = Messages()
  getattr(sm, field)["controlsState"] = value
  assert steering_badge(sm, 100, 1_000_000_000)[0] == "--"


def test_legacy_and_invalid_states_cannot_suggest_a_source():
  sm = Messages()
  state = sm["controlsState"]
  state.parallaxSteeringStatusValid = False
  assert steering_badge(sm, 100, 1_000_000_000)[0] == "--"
  sm["controlsState"] = NS(parallaxSteeringStatusValid=True, activeLaneLine=True,
                          modelCurveCenteringEnabled=True, parallaxSteeringActive=True)
  assert steering_badge(sm, 100, 1_000_000_000)[0] == "--"


def test_compact_badge_refreshes_on_cached_frames_and_yields_to_alerts(monkeypatch):
  path = Path(__file__).parents[1] / "mici/onroad/hud_renderer.py"
  cls = next(n for n in ast.parse(path.read_text()).body if isinstance(n, ast.ClassDef) and n.name == "HudRenderer")
  methods = [n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name in ("_render", "_draw_steering_source")]
  ui = NS(started=True, started_frame=100, sm=Messages())
  text = Mock()
  rl = Mock()
  now = 1_010_000_000
  env = dict(ui_state=ui, time=NS(monotonic_ns=lambda: now), rl=rl, draw_text_ui_style=text,
             steering_badge=steering_badge, multilang=NS(language="zh-CHT"))
  monkeypatch.setitem(sys.modules, "openpilot.common.indicator_display", NS(draw=Mock()))
  exec(compile(ast.Module(body=methods, type_ignores=[]), str(path), "exec"), env)
  hud = Mock(_overlay_state=NS(key=1, enabled=True, urgent=False), _can_draw_top_icons=True, _show_wheel_critical=False)
  hud._draw_steering_source = lambda rect: env["_draw_steering_source"](hud, rect)
  rect = NS(x=12, y=7, width=476, height=240)
  env["_render"](hud, rect)
  assert text.call_args.args[:3] == ("V1.5", 94, 224)
  ui.sm["controlsState"].steeringTargetSource = "parallax"
  env["_render"](hud, rect)
  assert text.call_args.args[0] == "--"
  ui.sm["controlsState"].parallaxSteeringActive = True
  env["_render"](hud, rect)
  assert text.call_args.args[0] == "PX"
  text.reset_mock()
  hud._can_draw_top_icons = False
  env["_render"](hud, rect)
  hud._can_draw_top_icons, hud._show_wheel_critical = True, True
  env["_render"](hud, rect)
  text.assert_not_called()

  # The previous PX event expired while the alert was visible.
  hud._show_wheel_critical = False
  now = 1_200_000_001
  env["_render"](hud, rect)
  assert text.call_args.args[0] == "--"
  ui.sm.logMonoTime["controlsState"] = now
  env["_render"](hud, rect)
  assert text.call_args.args[0] == "PX"
  ui.sm.valid["controlsState"] = False
  env["_render"](hud, rect)
  assert text.call_args.args[0] == "--"
  text.reset_mock()
  ui.started = False
  env["_render"](hud, rect)
  text.assert_not_called()
