"""Render matched navigation/monitor fixtures through either native HUD. Run each checkout in a separate process."""

import argparse
from dataclasses import replace
from contextlib import ExitStack, contextmanager
from pathlib import Path
import sys
import time
from unittest.mock import patch

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("output", type=Path)
parser.add_argument(
    "--mac-reference", type=Path, help="upstream checkout with the pinned Mac display overlays installed"
)
args = parser.parse_args()
root = args.mac_reference or Path(__file__).resolve().parents[2]
sys.path[:0] = [str(root), str(root / "openpilot/selfdrive/carrot/cluster")]
from cluster_simulator import ClusterSimulator
from cluster_models import (
    DetectedVehicle,
    LaneMarking,
    ModelPathPoint,
    NaviGuidanceInfo,
    NaviItemMeta,
    NaviLiveState,
    NaviRouteInfo,
    NaviSpeedInfo,
    NaviStatusInfo,
    NaviTrafficLightInfo,
    SimulatorInput,
)
import cluster_renderer as native
from cluster_system_monitor import SystemStats

if args.mac_reference:
    import hud_style as mac

    themes = mac.THEMES
else:
    from c4_hud_style import Appearance, STYLES

    themes = STYLES


def line(offset):
    return tuple(ModelPathPoint(float(d), offset) for d in range(0, 81, 4))


state = ClusterSimulator().update(SimulatorInput(), 0.05)
ids = (
    {"live_brake_lamps": False}
    if args.mac_reference
    else {"car_fingerprint": "HYUNDAI_IONIQ_5", "ego_brake_lights": False}
)
state = replace(
    state,
    onroad=True,
    gear_text="D",
    speed_kph=72.0,
    display_speed_kph=72.0,
    cruise_kph=80,
    speed_limit_kph=80,
    speed_limit_source="v",
    left_road_edge_points=line(-5.4),
    right_road_edge_points=line(5.4),
    left_road_edge_confidence=0.95,
    right_road_edge_confidence=0.95,
    model_path=line(0.0),
    lanes=tuple(
        LaneMarking(o, color=(225, 230, 235), style="dashed", model_points=line(o * 3.6))
        for o in (-1.5, -0.5, 0.5, 1.5)
    ),
    detected_vehicles=tuple(
        DetectedVehicle(key, d, lat, source="radarState", primary=key == "L1", absolute_speed_kph=speed)
        for key, d, lat, speed in (("L1", 24.0, 0.0, 68.0), ("L3", 17.0, 3.6, 74.0), ("L4", 39.0, -3.6, 76.0))
    ),
    **ids,
)


class FrameClock:
    now = 100.0

    def monotonic(self):
        return self.now

    def __getattr__(self, name):
        return getattr(time, name)


def navigation(now):
    meta = NaviItemMeta(1, 0, now)
    return NaviLiveState(
        1,
        "fixture",
        current=NaviGuidanceInfo(meta, 800, 45, 13, "縣道120", "右轉"),
        speed=NaviSpeedInfo(meta, 58.0, road_limit_kph=60, sdi_type=0, sdi_distance_m=350, sdi_speed_limit_kph=50),
        traffic_light=NaviTrafficLightInfo(
            distance_m=180, red_on=True, red_s=24, meta=meta, counter_s=24, source="amap_auto"
        ),
        status=NaviStatusInfo(meta, "navigation", True, False, True),
        route=NaviRouteInfo(meta, 12300, 900, 2000, 120, 14300),
    )


@contextmanager
def tesla_reference(light):
    """Reproduce both known design inputs independently of the selected C4 material.

    c7632dc uses the original dark palette and camera. Long Test fbd62aa614
    deliberately switched the canvas and viewpoint. Neither image is a
    substitute for the other. Keep the actual light render in tesla-*.png.
    """
    from cluster_config import DARK_CLUSTER_THEME, LIGHT_CLUSTER_THEME
    if light:
        palette = replace(LIGHT_CLUSTER_THEME, bg=(235, 239, 243), panel_bg=(249, 250, 252),
                          road=(195, 202, 210), road_edge=(110, 121, 132),
                          lane_marking_border=(85, 99, 112, 182), path_shadow=(47, 83, 123, 85),
                          path_body=(47, 129, 222, 218), path_highlight=(219, 240, 255, 236),
                          primary_vehicle=(42, 58, 74), model_vehicle=(89, 105, 120))
        canvas = ((235, 239, 243), (209, 214, 220), (112, 142, 172))
        camera = (-11.2, 5.7, 21.0, -0.2, 35.0, 2.05)
    else:
        panel = (24, 27, 32)
        palette = replace(DARK_CLUSTER_THEME, bg=(12, 14, 17), panel_bg=panel, gauge_bg=panel,
                          route_panel_bg=panel, route_video_bg=(12, 14, 17), faint=(95, 104, 115),
                          road=(48, 51, 56), road_edge=(151, 159, 170),
                          lane_marking_border=(24, 28, 34, 170), road_edge_backing=(16, 19, 24, 196),
                          path_shadow=(20, 29, 44, 90))
        canvas = ((10, 12, 15), (29, 33, 39), (104, 116, 130))
        camera = (-12.8, 4.8, 19.0, -0.2, 33.0, 2.05)
    with (patch.object(native, "material", return_value=palette),
          patch.dict(native.art.SCENE_ART, tesla=canvas),
          patch.dict(native.art.REFERENCE_SCENES, tesla=camera)):
        yield


args.output.mkdir(parents=True, exist_ok=True)
r = native.ClusterUiRenderer(width=1920, height=462, theme_mode="dark", screen_mode=0, language="zh-TW")
r.show_indicator_info = False
r.open(hidden=True)
try:
    with ExitStack() as stack:
        clock = FrameClock()
        stack.enter_context(patch.object(native, "time", clock))
        stack.enter_context(patch.object(r._system_stats, "sample", return_value=SystemStats()))
        if not args.mac_reference:
            from openpilot.selfdrive.carrot import signal_mode

            stack.enter_context(patch.object(signal_mode, "_next_read", float("inf")))
        for style, theme in enumerate(themes[1:], 1):
            if args.mac_reference:
                mac.HUD_THEME, mac.HUD_PANEL = theme, "auto"
                current = state
            else:
                current = replace(state, c4_appearance=Appearance(style))
            for label, mode in (("monitor", 2), ("navigation", 7)):
                clock.now += 1.
                visible = replace(current, navi_live=navigation(clock.now) if mode == 7 else None)
                # Warm the text atlas and advance past the reference border transition.
                r.render_to_png_bytes(visible)
                clock.now += 0.25
                r.render_to_file(visible, args.output / f"{theme}-{label}.png")
                assert r._effective_screen_mode(visible) == mode, (theme, label)
                if not args.mac_reference and theme == "tesla":
                    from PIL import Image, ImageChops
                    with tesla_reference(False):
                        r.render_to_png_bytes(visible)
                        r.render_to_file(visible, args.output / f"tesla-c7632dc-{label}.png")
                    with tesla_reference(True):
                        r.render_to_png_bytes(visible)
                        r.render_to_file(visible, args.output / f"tesla-fbd62aa614-{label}.png")
                    with (Image.open(args.output / f"tesla-{label}.png") as actual,
                          Image.open(args.output / f"tesla-fbd62aa614-{label}.png") as light,
                          Image.open(args.output / f"tesla-c7632dc-{label}.png") as dark):
                        assert actual.size == light.size == dark.size == (1920, 462)
                        surface = actual.convert("RGB")
                        assert ImageChops.difference(surface, light.convert("RGB")).getbbox() is None, label
                        assert ImageChops.difference(surface, dark.convert("RGB")).getbbox() is not None, label
finally:
    r.close()
