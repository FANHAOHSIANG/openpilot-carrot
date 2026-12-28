from dataclasses import replace
from pathlib import Path
import sys
from types import SimpleNamespace
import pytest

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT), str(ROOT / "openpilot/selfdrive/carrot/cluster")]
from c4_hud_style import Appearance, DEFAULT, FlowGate, STYLES, read_appearance
from cluster_live import OpenpilotLiveSource, standby_state
from openpilot.selfdrive.carrot.server.services.hud_effect_settings import validate_hud_effect_update

KEYS = ("ClusterC4HudWarpOnAccel", "ClusterC4HudWarpOffAccel", "ClusterC4HudWarpDwellMs")
VALUES = dict(zip(KEYS, (18, 12, 350)), ClusterC4HudStyle=6, ClusterC4HudWarpStyle=1)


def sample(t, **values):
    state = replace(
        standby_state(),
        gear_text="D",
        speed_kph=60.0,
        accel_mps2=2.0,
        onroad=True,
        c4_received=t,
        c4_fresh_until=t + 0.25,
        c4_appearance=Appearance(6, 1),
        road_edge_filter_active=True,
        ego_brake_lights=False,
    )
    return replace(state, **values)


def test_web_ids_and_native_group():
    assert read_appearance({"ClusterMacHudStyle": 7, "ClusterMacHudWarp": 2}) == DEFAULT
    assert read_appearance(VALUES) == Appearance(6, 1)
    for key in KEYS:
        assert read_appearance({k: v for k, v in VALUES.items() if k != key}).flow == 0
    for key, v in zip(KEYS, (8, 18, 250)):
        invalid = {**VALUES, key: v}
        assert not read_appearance(invalid).flow
        with pytest.raises(ValueError):
            validate_hud_effect_update(key, v, lambda keys, defaults: invalid)
        validate_hud_effect_update("ClusterC4HudWarpStyle", 0, lambda *_: invalid)


@pytest.mark.parametrize("fps", [5, 10])
@pytest.mark.parametrize("flow", [1, 2])
def test_timing(fps, flow):
    g = FlowGate()
    a = Appearance(7, flow)

    def step(t, accel):
        g.step(sample(t, accel_mps2=accel, c4_appearance=a), t, 0)

    for i in range(fps * 2):
        step(i / fps, 1.7)
        assert not g.active
    for i in range(fps + 1):
        step(2 + i / fps, 2.0)
        assert g.active == (i / fps >= 0.35)
    step(3 + 1 / fps, 1.3)
    assert g.active
    step(3 + 2 / fps, 1.0)
    assert not g.active
    for i in range(3, 6):
        step(3 + i / fps, 1.0)
    assert g.amount == 0
    step(5.0, 2.0)
    step(5.0 + 2 / fps, 2.0)  # skipped frame at 5 Hz exceeds reviewed 250 ms gap
    assert g.pending == (5.0 + 2 / fps if fps == 5 else 5.0)
    step(4.0, 2.0)
    assert g.pending == 4.0


def test_age_uses_source_receipt_on_new_and_reused_object():
    g = FlowGate()
    for i in range(6):
        state = sample(10 + i / 10)
        g.step(state, 10 + i / 10, 0)
    g.step(state, 10.7, 0)
    assert g.active
    g.step(replace(state), 10.76, 0)
    assert not g.active and not g.amount


@pytest.mark.parametrize(
    "changes",
    [
        {"left_signal": True},
        {"right_signal": True},
        {"left_signal": True, "right_signal": True},
        {"left_blindspot": True},
        {"right_blindspot": True},
        {"lane_change_phase": "active"},
        {"c4_fresh_until": 0.0},
        {"ego_brake_lights": True},
        {"ego_brake_lights": None},
        {"longitudinal_plan_fcw": True},
        {"hard_brake_predicted": True},
        {"should_stop": True},
        {"longitudinal_plan_should_stop": True},
        {"alert": object()},
        {"camera_view_mode": 2},
        {"surround_view_active": True},
        {"gear_text": "R"},
        {"gear_text": "P"},
        {"c4_appearance": DEFAULT},
        {"road_edge_filter_active": False},
        {"speed_kph": float("nan")},
    ],
)
def test_immediate_cut(changes):
    g = FlowGate()
    for i in range(6):
        g.step(sample(i / 10), i / 10, 0)
    assert g.active
    g.step(sample(0.6, **changes), 0.6, 0)
    assert g.amount == 0 and not g.active and g.pending is None


def test_live_deadline_ignores_state_rebuilds_and_requires_valid_sources():
    source = OpenpilotLiveSource.__new__(OpenpilotLiveSource)
    services = ("carState", "modelV2", "longitudinalPlan", "selfdriveState", "deviceState")
    source.sm = SimpleNamespace(
        alive=dict.fromkeys(services, True),
        valid=dict.fromkeys(services, True),
        recv_time=dict.fromkeys(services, 12.0),
    )
    car = SimpleNamespace(gearShifter="drive", canValid=True, brakePressed=False)
    assert source._c4_flow_deadline(car, 12.1) == source._c4_flow_deadline(car, 12.2) == 12.25
    for service in services:
        source.sm.valid[service] = False
        assert source._c4_flow_deadline(car, 12.1) == 0
        source.sm.valid[service] = True
    car.brakePressed = True
    assert not source._c4_flow_deadline(car, 12.1)


@pytest.mark.parametrize("fps", [5, 10])
def test_sampled_recorded_guard_edges(fps):
    sys.path.insert(0, str(ROOT / "tools/hud_port"))
    from render_evidence import FIXTURE, recorded_state
    import json

    data = json.loads(FIXTURE.read_text())
    for clip in data["clips"]:
        gate = FlowGate()
        starts = 0
        for tick in range(int(len(clip["rows"]) * clip["step"] * fps)):
            t = tick / fps
            row = clip["rows"][int(t / clip["step"] + 1e-8)]
            state = recorded_state(replace(standby_state(), c4_appearance=Appearance(6, 1)), data, row, t)
            was_active = gate.active
            gate.step(state, t, 0)
            starts += gate.active and not was_active
        assert starts == int(clip["id"] == "case-3")


def test_native_panel_selection_and_route_expiry(monkeypatch):
    import cluster_renderer as native
    from cluster_models import NaviGuidanceInfo, NaviItemMeta, NaviLaneInfo, NaviLiveState, NaviStatusInfo

    renderer = native.ClusterUiRenderer(width=1920, height=462, screen_mode=0)
    meta = NaviItemMeta(1, 0, 100.)
    live = NaviLiveState(1, "test", current=NaviGuidanceInfo(meta, 800, 45, 13),
                         status=NaviStatusInfo(meta, "navigation", True, False, True))
    state = sample(100., navi_live=live)
    renderer._c4_style = 7
    for now, expected in ((99., 2), (100., 7), (105.99, 7), (106., 2)):
        monkeypatch.setattr(native.time, "monotonic", lambda: now)
        assert renderer._effective_screen_mode(state) == expected
        assert renderer._c4_compact_navigation(state) == (expected == 7)
    monkeypatch.setattr(native.time, "monotonic", lambda: 101.)
    lane = NaviLaneInfo(meta, 3, 150, True, True, 1, 13)
    detailed = replace(state, navi_live=replace(live, lane_current=lane))
    assert renderer._effective_screen_mode(detailed) == native.CLUSTER_SCREEN_MODE_DEFAULT
    assert not renderer._c4_compact_navigation(detailed)
    for mode in (2, 5, 6):
        renderer.set_screen_mode(mode)
        assert renderer._effective_screen_mode(state) == mode
        assert not renderer._c4_compact_navigation(state)
    renderer.set_screen_mode(0)
    renderer.set_panel_layout(1)
    assert not renderer._c4_reference_layout(state)
    renderer.set_panel_layout(0)
    renderer._c4_style = 0
    assert renderer._effective_screen_mode(state) == native.CLUSTER_SCREEN_MODE_DEFAULT
    assert renderer._effective_screen_mode(replace(state, navi_live=None)) == native.CLUSTER_SCREEN_MODE_TRIP_REPORT


def test_independent_cruise_gate_preserves_strong_acceleration_threshold():
    from hud_cruise_flow import CruiseGate, eligible
    from c4_hud_style import read_appearance
    a = read_appearance({**VALUES, "ClusterC4HudStyle": 1, "ClusterC4HudCruiseFlow": 2})
    assert a.cruise == 2 and a.flow == 1 and a.start == 1.8
    off = read_appearance({**VALUES, "ClusterC4HudWarpStyle": 0, "ClusterC4HudCruiseFlow": 1})
    assert off.cruise == 1 and off.flow == 0
    normal, strong = CruiseGate(), FlowGate()
    for i in range(11):
        t = i / 10
        s = sample(t, accel_mps2=0., c4_appearance=a)
        normal.step(s.speed_kph,t,s.c4_received,enabled=eligible(s,t,s.c4_received,s.c4_fresh_until,"ego_brake_lights"),context=1)
        strong.step(s,t,1)
        assert normal.amount > 0 and strong.amount == 0
    s = replace(s, alert=object())
    assert not eligible(s, t, s.c4_received, s.c4_fresh_until, "ego_brake_lights")
    normal.step(s.speed_kph,t,s.c4_received,enabled=False,context=1)
    assert normal.amount == 0


@pytest.mark.parametrize("style_id", range(len(STYLES)), ids=STYLES)
def test_each_theme_honors_explicit_cruise_without_enabling_warp(monkeypatch, style_id):
    from unittest.mock import Mock
    import cluster_renderer as native
    import hud_ar_finish

    a = read_appearance({"ClusterC4HudStyle": style_id, "ClusterC4HudCruiseFlow": 2,
                         "ClusterC4HudWarpStyle": 2 if style_id == 0 else 0})
    assert a == Appearance(style=style_id, cruise=2)

    renderer = native.ClusterUiRenderer(width=1920, height=462, screen_mode=0)
    renderer.show_indicator_info = False
    monkeypatch.setattr(renderer, "_render_world", lambda state, *_: renderer._draw_c4_flow(state)
                        if renderer._c4_gate.amount or renderer._c4_cruise.amount else None)
    monkeypatch.setattr(renderer, "_draw_hud", Mock())
    monkeypatch.setattr(renderer, "_draw_alert_overlay", Mock())
    monkeypatch.setattr(renderer, "_ev6_park_screen_active", lambda *_: False)
    monkeypatch.setattr(renderer, "_ev6_reverse_screen_active", lambda *_: False)
    stroke = Mock()
    monkeypatch.setattr(hud_ar_finish, "draw_flow_stroke", stroke)
    monkeypatch.setattr(native.time, "monotonic", lambda: 12.1)
    steady = sample(12., c4_appearance=a, accel_mps2=0.)

    renderer.render(steady, (False, False))
    assert renderer._c4_style == style_id
    assert renderer._c4_gate.amount == 0
    assert renderer._c4_cruise.amount > 0
    assert stroke.call_count > 0

    # A prior visible frame must not carry its decoration into any blocked frame.
    for blocked in (replace(steady, ego_brake_lights=True),
                    replace(steady, left_signal=True),
                    replace(steady, alert=object()),
                    replace(steady, camera_view_mode=2),
                    replace(steady, c4_fresh_until=12.05),
                    replace(steady, gear_text="P"),
                    replace(steady, c4_appearance=DEFAULT)):
        stroke.reset_mock()
        renderer.render(blocked, (False, False))
        assert renderer._c4_cruise.amount == renderer._c4_gate.amount == 0
        stroke.assert_not_called()

    # The setting must be explicit; unset, disabled or corrupt values add no flow.
    for value in (None, 0, "2", 3, True):
        assert read_appearance({"ClusterC4HudStyle": 0, "ClusterC4HudCruiseFlow": value}) == DEFAULT


@pytest.mark.parametrize("style,mode,expected_dark", [("tesla", "dark", False), ("hyundai", "light", True),
                                                       ("original", "light", False), ("original", "dark", True)])
def test_cruise_strokes_use_rendered_panel_contrast(monkeypatch, style, mode, expected_dark):
    import cluster_renderer as native
    renderer = native.ClusterUiRenderer(width=1920, height=462, theme_mode=mode, screen_mode=0)
    renderer._c4_style = STYLES.index(style)
    renderer._c4_cruise.amount = .65
    strokes = []
    def capture(cx, phase, amount, accent, night, *args, **kwargs):
        strokes.append(night)
        return ()
    monkeypatch.setattr(native, "cruise_streaks", capture)
    renderer._draw_c4_flow(sample(12., c4_appearance=Appearance(renderer._c4_style, cruise=2)))
    assert strokes == [expected_dark]
