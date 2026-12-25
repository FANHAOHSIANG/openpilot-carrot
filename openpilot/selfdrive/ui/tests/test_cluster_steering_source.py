"""Read-only physical HUD rendering and JetLink transport regression checks."""
import ast
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock

import pytest

from openpilot.selfdrive.ui.steering_source import cluster_badge, cluster_steering_sample, steering_badge

ROOT = Path(__file__).resolve().parents[4]
STAMP = 8_000_000_000


class Messages(dict):
  def __init__(self, source):
    super().__init__(controlsState=NS(parallaxSteeringStatusValid=True, steeringTargetSource=source,
                                     parallaxSteeringActive=source == "parallax",
                                     modelCurveCenteringDelta=0.0001 if source == "centering" else 0.0))
    self.valid = {"controlsState": True}
    self.alive = self.valid.copy()
    self.recv_frame = {"controlsState": 1}
    self.logMonoTime = {"controlsState": STAMP}


@pytest.fixture(scope="module")
def draw():
  renderer = ROOT / "openpilot/selfdrive/carrot/cluster/cluster_renderer.py"
  tree = ast.parse(renderer.read_text())
  funcs = {node.name: node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)}
  assert "self._draw_steering_source(state, screen_mode)" in ast.unparse(funcs["_draw_hud"])
  env = dict(ClusterUiState=object, CLUSTER_SCREEN_MODE_NAVI=2, CLUSTER_SCREEN_MODE_DEBUG_GRAPH=3,
             NAVI_MODE_MAP_X=300, time=NS(monotonic_ns=lambda: STAMP + 100))
  exec(compile(ast.Module([funcs["_draw_steering_source"]], []), str(renderer), "exec"), env)
  return env["_draw_steering_source"]


@pytest.mark.parametrize("source,expected", [
  ("parallax", "PX"), ("centering", "V1.5"), ("model", "MODEL"),
  ("lane", "LANE"), ("off", "OFF"), ("unknown", "--"),
])
def test_cluster_draw_matches_onboard(draw, source, expected):
  sm = Messages(source)
  sample = cluster_steering_sample(sm, STAMP)
  state = NS(onroad=True, gear_text="D", steering_sample=sample)
  label, color = steering_badge(sm, 0, STAMP)
  assert label == expected
  for mode, center in ((0, 1082), (2, 758), (3, 82)):
    hud = Mock()
    hud._driving_hud_offset_design_x.return_value = 600
    draw(hud, state, mode)
    args = hud._draw_text.call_args.args
    assert (args[0], args[1], args[4]) == (label, center, color)
  assert cluster_badge(sample, STAMP + 200_000_000) == (label, color)
  assert cluster_badge(sample, STAMP + 200_000_001)[0] == "--"


@pytest.mark.parametrize("road,gear,size", [(False, "D", 0), (True, "P", 0), (True, "R", 0), (True, "D", 1)])
def test_cluster_visibility(draw, road, gear, size):
  hud = Mock()
  draw(hud, NS(onroad=road, gear_text=gear, alert=NS(size=size)), 0)
  assert not hud.mock_calls


def test_unknown_data_is_not_off():
  assert cluster_steering_sample({}, STAMP) == ("--", 0)
  assert cluster_steering_sample(Messages("off"), STAMP - 1) == ("--", 0)
  assert cluster_badge(("PX", STAMP), STAMP - 1)[0] == "--"


def test_conflicting_source_does_not_reach_cluster_or_jetlink():
  sm = Messages("parallax")
  sm["controlsState"].parallaxSteeringActive = False
  assert cluster_steering_sample(sm, STAMP) == ("--", 0)
  sm["controlsState"].steeringTargetSource = "centering"
  assert cluster_steering_sample(sm, STAMP) == ("--", 0)


def test_usb_display_budget_and_dequeue_time(tmp_path):
  spec = importlib.util.spec_from_file_location("hud_protocol", ROOT / "tools/jetlink/hud_protocol.py")
  protocol = importlib.util.module_from_spec(spec)
  spec.loader.exec_module(protocol)
  payload = {"events": {}, "cameras": {"road_hd": ""}}
  payload["cameras"]["road_hd"] = "a" * (96 * 1024 - len(protocol.encode_snapshot(payload)))
  assert json.loads(protocol.encode_snapshot({"steering_source": "MODEL", **payload})) == payload
  publisher = protocol.Publisher.__new__(protocol.Publisher)
  publisher.path = tmp_path / "hud.packet"
  publisher.last_sent = 0
  now = protocol.time.monotonic()
  publisher.path.write_bytes(protocol.HEADER.pack(now) + protocol.encode_snapshot({"steering_source": "PX"}))
  packet = json.loads(publisher.packet())
  assert packet["steering_tx_ns"] >= round(now * 1e9)
  assert packet["steering_source"] == "PX"
  assert publisher.packet() is None
