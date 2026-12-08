"""Display-only settings and admission for the directly connected cluster."""

from dataclasses import dataclass, replace
from functools import lru_cache
from math import isfinite

from cluster_config import DARK_CLUSTER_THEME

# Mac Web 0 means local; Mac Web 1..11 correspond to C4 0..10.
STYLES = ("original", "ar", "oem", "minimal", "tesla", "bmw", "hyundai", "premium", "technology", "clarity", "fusion")
# Non-semantic materials from hud_style and hud_signature at c7632dc.
MATERIALS = (
    None,
    ((4, 10, 16), (12, 30, 42), (61, 97, 113)),
    ((6, 9, 13), (21, 29, 38), (67, 83, 99)),
    ((0, 0, 0), (12, 14, 17), (63, 70, 78)),
    ((12, 14, 17), (24, 27, 32), (95, 104, 115)),
    ((6, 9, 18), (19, 27, 48), (76, 94, 125)),
    ((5, 15, 18), (17, 37, 39), (88, 137, 132)),
    ((12, 11, 9), (28, 25, 19), (132, 115, 86)),
    ((2, 10, 16), (8, 28, 37), (53, 122, 143)),
    ((8, 11, 15), (21, 27, 35), (121, 137, 152)),
    ((12, 10, 20), (30, 25, 43), (126, 112, 151)),
)


@lru_cache(maxsize=11)
def material(style):
    bg, panel, border = MATERIALS[style]
    return replace(
        DARK_CLUSTER_THEME, bg=bg, panel_bg=panel, gauge_bg=panel, route_panel_bg=panel, route_video_bg=bg, faint=border
    )


@dataclass(frozen=True, slots=True)
class Appearance:
    style: int = 0
    flow: int = 0
    start: float = 1.8
    release: float = 1.2
    dwell: float = 0.35


DEFAULT = Appearance()


def read_appearance(params):
    """Params.get returns typed integers, and None for absent/undecodable keys."""
    if params is None:
        return DEFAULT
    try:
        style = params.get("ClusterC4HudStyle")
        if type(style) is not int or not 0 < style < len(STYLES):
            return DEFAULT
        flow = params.get("ClusterC4HudWarpStyle")
        if type(flow) is not int or flow not in (1, 2):
            return Appearance(style)
        values = tuple(params.get("ClusterC4Hud" + suffix) for suffix in ("WarpOnAccel", "WarpOffAccel", "WarpDwellMs"))
        if values == (None, None, None):
            return Appearance(style, flow)
        if all(type(v) is int for v in values):
            start, release, dwell = values
            if 5 <= start <= 40 and 1 <= release < start and 300 <= dwell <= 2000:
                return Appearance(style, flow, start / 10, release / 10, dwell / 1000)
        return Appearance(style)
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
