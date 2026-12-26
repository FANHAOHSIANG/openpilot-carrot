"""Display-only settings and admission for the directly connected cluster."""

from dataclasses import dataclass, replace
from functools import lru_cache
from math import isfinite

from cluster_config import DARK_CLUSTER_THEME

# Mac Web 0 means local; Mac Web 1..11 correspond to C4 0..10.
STYLES = ("original", "ar", "oem", "minimal", "tesla", "bmw", "hyundai", "premium", "technology", "clarity", "fusion")


@lru_cache(maxsize=11)
def material(style):
    from c4_hud_art import PALETTES, ROAD_ACCENTS

    choice = STYLES[style]
    if choice == "tesla":
        from cluster_config import LIGHT_CLUSTER_THEME
        # Preserve native warning colours. Match the light driving canvas on both HUDs.
        return replace(LIGHT_CLUSTER_THEME, bg=(235,239,243), panel_bg=(249,250,252),
                       road=(195,202,210), road_edge=(110,121,132),
                       lane_marking_border=(85,99,112,182), path_shadow=(47,83,123,85),
                       path_body=(47,129,222,218), path_highlight=(219,240,255,236),
                       primary_vehicle=(42,58,74), model_vehicle=(89,105,120))
    bg, panel, road, border = PALETTES[choice]
    edge, lane_border, backing, shadow = ROAD_ACCENTS[choice]
    return replace(
        DARK_CLUSTER_THEME,
        bg=bg,
        panel_bg=panel,
        gauge_bg=panel,
        route_panel_bg=panel,
        route_video_bg=bg,
        faint=border,
        road=road,
        road_edge=edge,
        lane_marking_border=lane_border,
        road_edge_backing=backing,
        path_shadow=shadow,
    )


@dataclass(frozen=True, slots=True)
class Appearance:
    style: int = 0
    flow: int = 0
    start: float = 1.8
    release: float = 1.2
    dwell: float = 0.35
    cruise: int = 0


DEFAULT = Appearance()


def read_appearance(params):
    """Params.get returns typed integers, and None for absent/undecodable keys."""
    if params is None:
        return DEFAULT
    try:
        style = params.get("ClusterC4HudStyle")
        if type(style) is not int or not 0 <= style < len(STYLES):
            return DEFAULT
        # New speed-driven layer is independent of the sustained-acceleration
        # gate. A missing key on an older Params build preserves the old look.
        try:
            cruise = params.get("ClusterC4HudCruiseFlow")
        except Exception:
            cruise = 0
        cruise = cruise if type(cruise) is int and cruise in (1, 2) else 0
        # Original retains native materials and has no sustained-acceleration effect.
        if style == 0:
            return Appearance(cruise=cruise)
        flow = params.get("ClusterC4HudWarpStyle")
        if type(flow) is not int or flow not in (1, 2):
            return Appearance(style, cruise=cruise)
        values = tuple(params.get("ClusterC4Hud" + suffix) for suffix in ("WarpOnAccel", "WarpOffAccel", "WarpDwellMs"))
        if values == (None, None, None):
            return Appearance(style, flow, cruise=cruise)
        if all(type(v) is int for v in values):
            start, release, dwell = values
            if 5 <= start <= 40 and 1 <= release < start and 300 <= dwell <= 2000:
                return Appearance(style, flow, start / 10, release / 10, dwell / 1000, cruise)
        return Appearance(style, cruise=cruise)
    except Exception:
        # Older Params builds reject unknown keys during a rolling update.
        return DEFAULT


class FlowGate:
    """Elapsed-time hysteresis adapted from MacVision/hud_warp.py at c7632dc."""

    def __init__(self):
        self.reset()

    def reset(self):
        self.context = self.last = self.pending = self.received = None
        self.active = False
        self.amount = self.phase = 0.0

    def step(self, s, now, context):
        a = s.c4_appearance
        if (
            not a.flow
            or a.style not in (1, 4, 5, 6, 7, 8, 10)
            or not isfinite(now)
            or not s.c4_received <= now < s.c4_fresh_until
            or not s.onroad
            or s.gear_text not in ("D", "1", "2", "3", "4", "5", "6", "7", "8")
            or not s.road_edge_filter_active
            or s.camera_view_mode
            or s.surround_view_active
            or s.alert is not None
            or s.left_signal
            or s.right_signal
            or s.left_blindspot
            or s.right_blindspot
            or s.ego_brake_lights is not False
            or s.hard_brake_predicted
            or s.longitudinal_plan_fcw
            or s.should_stop
            or s.longitudinal_plan_should_stop
            or s.lane_change
            or s.lane_change_phase not in ("idle", "off", "inactive")
            or not 1 <= s.speed_kph <= 350
            or not 0 < s.accel_mps2 <= 8
        ):
            self.reset()
            return
        key = a, context
        if (
            self.context != key
            or self.last is None
            or not 0 <= now - self.last <= 0.25
            or not 0 <= s.c4_received - self.received <= 0.25
        ):
            self.reset()
        dt = 0 if self.last is None else now - self.last
        self.last, self.context, self.received = now, key, s.c4_received
        if s.accel_mps2 < a.release:
            self.active = False
        if not self.active:
            if s.accel_mps2 >= a.start:
                if self.pending is None:
                    self.pending = now
                self.active = now - self.pending >= a.dwell - 1e-9
            else:
                self.pending = None
        if self.active:
            target = 0.6 + 0.4 * min(1.0, max(0.0, (s.accel_mps2 - a.start) / 1.7))
            self.amount = (
                max(target, self.amount - dt * 2) if self.amount > target else min(target, self.amount + dt / 0.18)
            )
        else:
            self.amount = max(0.0, self.amount - dt / 0.25)
        self.phase = (self.phase + dt * (0.75 + 0.15 * max(0.0, s.accel_mps2 - a.start))) % 1.0
