"""Render the direct USB driving screen offline with the Long Test overlays."""
import os
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
import shutil
import subprocess
import sys
from unittest.mock import patch

import pytest

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT), str(ROOT / "openpilot/selfdrive/carrot/cluster")]
from c4_hud_style import Appearance, STYLES
from cluster_live import standby_state
from cluster_models import ClusterAlert
from cluster_renderer import ClusterUiRenderer
from cluster_system_monitor import SystemStats
from c4_hud_usb import renderer_for
from openpilot.selfdrive.carrot import signal_mode


def drive():
    return replace(standby_state(), onroad=True, gear_text="D", speed_kph=68., display_speed_kph=68.,
                   carrot_cruise_label="Carrot+", carrot_cruise_color=(0, 255, 0, 230))


def test_usb_drive_layout_needs_fonts_and_a_forward_gear():
    renderer = renderer_for(ClusterUiRenderer)()
    state = drive()
    assert not renderer._modern(state)
    renderer._faces = {800: object(), 900: object()}
    assert renderer._modern(state)
    for gear in ("P", "R", "N", None):
        assert not renderer._modern(replace(state, gear_text=gear))
    assert not renderer._modern(replace(state, onroad=False))
    assert not renderer._modern(replace(state, alert=ClusterAlert("注意", "", size=2)))
    for style in range(1, len(STYLES)):
        assert not renderer._modern(replace(state, c4_appearance=Appearance(style)))
    assert not renderer._modern(replace(state, c4_appearance=Appearance(0, cruise=1)))


@pytest.mark.skipif(not shutil.which("xvfb-run"), reason="requires a virtual X server")
def test_direct_usb_frames():
    subprocess.run(["xvfb-run", "-a", sys.executable, __file__], check=True, cwd=ROOT,
                   env={**os.environ, "LIBGL_ALWAYS_SOFTWARE": "1"}, timeout=90)


def render_offline():
    with patch.object(signal_mode, "_next_read", float("inf")):
        r = renderer_for(ClusterUiRenderer)(width=1920, height=462, theme_mode="dark", screen_mode=5, language="zh-TW")
        r.open(hidden=True)
        try:
            with patch.object(r._system_stats, "sample", return_value=SystemStats()):
                state = drive()
                assert r._modern(state)
                for mode in (0, 5, 7):
                    r.set_screen_mode(mode)
                    frame = r.render_to_png_bytes(state)
                    assert frame.startswith(b"\x89PNG")
                    assert r.render_to_png_bytes(replace(state, display_speed_kph=88., speed_kph=88.)) != frame
                r.set_screen_mode(5)
                cruise = replace(state, cruise_kph=95, cruise_display_state="engaged", cruise_override_kph=80.,
                                 cruise_override_label="CAM", cruise_gap=2)
                with patch.object(r, "_type", wraps=r._type) as draw:
                    assert r.render_to_png_bytes(cruise).startswith(b"\x89PNG")
                    calls = [(str(c.args[0]), c.args[1], c.args[2]) for c in draw.call_args_list if len(c.args) >= 3]
                    assert (r._cruise_set_speed_text(cruise), 17, 219) in calls
                    assert ("CAM", 181, 185) in calls
                    assert (str(round(cruise.cruise_override_kph)), 181, 225) in calls
                assert r.render_to_png_bytes(replace(state, c4_appearance=Appearance(6))).startswith(b"\x89PNG")
                assert r.render_to_png_bytes(replace(state, alert=ClusterAlert("注意", "", size=2))).startswith(b"\x89PNG")
        finally:
            r.close()


def test_traditional_chinese_report_stays_on_localized_renderer():
    r = renderer_for(ClusterUiRenderer)(language="zh-TW")
    r._faces = {800: object(), 900: object()}
    state = drive()
    with patch.object(ClusterUiRenderer, "_draw_trip_report_panel_contents", autospec=True) as report:
        r._draw_trip_report_panel_contents(state)
        report.assert_called_once_with(r, state)


def test_corner_wire_flags_are_display_only_and_expire():
    from openpilot.cereal import log
    from cluster_live import OpenpilotLiveSource
    from cluster_models import LaneMarking
    import cluster_scene as scene

    class Stream(dict):
        pass

    frame = log.Event.new_message()
    frame.init("modelV2")
    frame.modelV2.meta.cornerBlockedLeft = True
    frame.modelV2.meta.cornerBlockedRight = True
    with log.Event.from_bytes(frame.to_bytes()) as event:
        source = object.__new__(OpenpilotLiveSource)
        stream = source.sm = Stream(carState=type("State", (), {"gearShifter": "drive"})(),
                                    modelV2=event.modelV2, radarState=object())
        stream.alive, stream.valid = dict.fromkeys(stream, True), dict.fromkeys(stream, True)
        stream.recv_time = dict.fromkeys(stream, 1.)
        stream.logMonoTime = dict.fromkeys(stream, 1_000_000_000)
        flags = source._corner_blocked(1.1)
        assert flags == (True, True)
        assert source._corner_blocked(1.36) == (False, False)
    state = replace(drive(), left_blindspot=True, corner_blocked=flags)
    offsets = scene._blocked_offsets(state, *state.corner_blocked)
    bsd = scene.bsd_lane_marking_offsets(state)
    assert scene.lane_marking_color_for_state(LaneMarking(-.5), bsd, offsets) == scene.RED
    assert scene.lane_marking_color_for_state(LaneMarking(.5), bsd, offsets) == (255, 134, 28)
    assert scene.cluster_scene_state_key(state) != scene.cluster_scene_state_key(replace(state, corner_blocked=(False, False)))


@pytest.mark.parametrize(("distance", "relative", "color"), [
    (24, 0, (247, 245, 242)), (11, 0, (247, 245, 242)), (10, 0, (245, 200, 76)),
    (6.5, 0, (245, 200, 76)), (6, 0, (242, 103, 119)), (30, -5, (247, 245, 242)),
    (30, -10, (245, 200, 76)), (30, -11, (242, 103, 119)), (30, None, (245, 200, 76)),
])
def test_usb_lead_colors_follow_c4_distance_and_closing_time(distance, relative, color):
    from modern_usb import lead_text_color

    vehicle = SimpleNamespace(longitudinal_m=distance, relative_speed_mps=relative, absolute_speed_kph=72.)
    assert lead_text_color(vehicle, 108.) == color


def test_usb_only_recolors_lead_one_in_drive_on_both_views():
    import cluster_renderer as cr
    from cluster_scene import vehicle_box
    from cluster_config import CLUSTER_RADAR_INFO_ALL_SPEED_DISTANCE

    r = renderer_for(ClusterUiRenderer)()
    r._faces = {800: object(), 900: object()}
    v = vehicle_box(0., 35., 0., 3.6, (255, 255, 255), False,
                    label="L1", source="radarState", longitudinal_m=30., absolute_speed_kph=72., primary=True)
    labels = [cr.VehicleMetricLabel(target, (cr.VehicleMetricLine("30 m", 1., 2., 3.),), (1, 2, 3))
              for target in (v, replace(v, label="L2"), replace(v, cut_in=True))]
    marker = SimpleNamespace(x=1., y=5., width=3., height=6.)

    def display(*args, **kwargs):
        with patch.object(ClusterUiRenderer, "_draw_vehicle_metric_labels", autospec=True) as draw:
            r._draw_vehicle_metric_labels(labels)
            drawn = draw.call_args.args[1]
            assert [item.color for item in drawn] == [(245, 200, 76), (1, 2, 3), (1, 2, 3)]
            camera = r._camera_vehicle_metric(v, CLUSTER_RADAR_INFO_ALL_SPEED_DISTANCE, marker, None, None, None)
            assert camera.color == drawn[0].color
            assert len(camera.lines) == 2

    with patch.object(ClusterUiRenderer, "render", side_effect=display):
        r.render(replace(drive(), speed_kph=108., display_speed_kph=120.))
    assert not r._drive
    with patch.object(ClusterUiRenderer, "_draw_vehicle_metric_labels", autospec=True) as draw:
        r._draw_vehicle_metric_labels(labels)
        assert draw.call_args.args[1] is labels


if __name__ == "__main__":
    render_offline()
