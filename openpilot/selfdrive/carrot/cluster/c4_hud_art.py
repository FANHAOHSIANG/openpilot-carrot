# Display artwork adapted from FANHAOHSIANG/carrotMAC-HUD at c7632dcdbf9e51f6f779b164dc89d84d0f6251ee.
"""Drawing profiles for the ten custom C4 themes, in 1920 × 480 design coordinates."""

from functools import lru_cache
from cluster_navi import LIVE_TTL_S, STATUS_TTL_S, ROUTE_TTL_S
import c4_hud_signature as signature

PALETTES = {
    "ar": ((4, 10, 16), (12, 30, 42), (43, 60, 72), (61, 97, 113)),
    "oem": ((6, 9, 13), (21, 29, 38), (37, 44, 53), (67, 83, 99)),
    "minimal": ((0, 0, 0), (12, 14, 17), (24, 27, 30), (63, 70, 78)),
    "tesla": ((12, 14, 17), (24, 27, 32), (48, 51, 56), (95, 104, 115)),
    "bmw": ((6, 9, 18), (19, 27, 48), (35, 42, 59), (76, 94, 125)),
    "hyundai": ((5, 15, 18), (17, 37, 39), (37, 55, 57), (88, 137, 132)),
    "premium": ((12, 11, 9), (28, 25, 19), (47, 43, 35), (132, 115, 86)),
    "technology": ((2, 10, 16), (8, 28, 37), (30, 50, 60), (53, 122, 143)),
    "clarity": ((8, 11, 15), (21, 27, 35), (42, 48, 56), (121, 137, 152)),
    "fusion": ((12, 10, 20), (30, 25, 43), (49, 44, 63), (126, 112, 151)),
}

FRAMES = {
    "ar": (16.0, 2.5, (67, 213, 233), 1.0),
    "oem": (12.0, 1.5, (154, 188, 211), 1.0),
    "minimal": (2.0, 1.0, (125, 145, 155), 0.94),
    "tesla": (22.0, 1.0, (212, 222, 232), 1.02),
    "bmw": (4.0, 3.0, (111, 169, 247), 1.0),
    "hyundai": (18.0, 2.0, (128, 218, 200), 0.98),
    "premium": (24.0, 2.6, (224, 178, 101), 1.02),
    "technology": (8.0, 3.2, (64, 215, 233), 1.04),
    "clarity": (6.0, 2.2, (206, 221, 235), 1.05),
    "fusion": (16.0, 2.8, (175, 159, 221), 1.03),
}

ROAD_ACCENTS = {
    "ar": ((74, 185, 207), (27, 117, 145, 180), (10, 37, 51, 196), (12, 100, 141, 100)),
    "oem": ((142, 165, 181), (12, 20, 27, 205), (9, 15, 22, 196), (0, 0, 0, 110)),
    "minimal": ((122, 135, 147), (3, 6, 10, 205), (4, 8, 12, 196), (0, 0, 0, 110)),
    "tesla": ((151, 159, 170), (24, 28, 34, 170), (16, 19, 24, 196), (20, 29, 44, 90)),
    "bmw": ((119, 160, 225), (25, 51, 99, 190), (12, 23, 49, 196), (24, 66, 140, 100)),
    "hyundai": ((123, 184, 170), (17, 62, 57, 180), (8, 28, 29, 196), (11, 55, 52, 90)),
    "premium": ((166, 150, 116), (38, 32, 22, 192), (25, 21, 16, 196), (23, 23, 24, 90)),
    "technology": ((75, 185, 211), (19, 88, 119, 175), (8, 28, 47, 196), (15, 89, 143, 105)),
    "clarity": ((153, 168, 181), (18, 26, 34, 205), (12, 19, 25, 196), (15, 47, 78, 85)),
    "fusion": ((156, 145, 183), (44, 35, 67, 180), (24, 19, 38, 196), (36, 29, 62, 95)),
}

SCENE_ART = {
    "ar": ((2, 12, 22), (16, 47, 60), (38, 178, 204)),
    "oem": ((8, 15, 24), (24, 33, 44), (119, 164, 194)),
    "minimal": ((0, 0, 0), (0, 0, 0), (76, 95, 107)),
    "tesla": ((10, 12, 15), (29, 33, 39), (104, 116, 130)),
    "bmw": ((4, 10, 26), (20, 37, 65), (54, 124, 235)),
    "hyundai": ((4, 14, 18), (22, 48, 49), (88, 174, 160)),
    "premium": ((9, 8, 7), (32, 28, 20), (164, 128, 69)),
    "technology": ((2, 8, 18), (12, 40, 59), (66, 211, 241)),
    "clarity": ((8, 11, 15), (24, 33, 42), (157, 177, 196)),
    "fusion": ((10, 8, 19), (34, 28, 48), (129, 113, 181)),
}

MATERIALS = {
    "ar": ("mesh", (0.0, 0.18, 0.5, 0.82, 1.0), 0.84),
    "oem": ("asphalt", (0.0, 0.14, 0.5, 0.86, 1.0), 1.0),
    "minimal": ("void", (0.0, 1.0), 0.0),
    "tesla": ("matte", (0.0, 1.0), 0.88),
    "bmw": ("satin", (0.0, 0.24, 0.5, 0.76, 1.0), 1.0),
    "hyundai": ("silk", (0.0, 0.08, 0.28, 0.5, 0.72, 0.92, 1.0), 0.94),
    "premium": ("silk", (0.0, 0.12, 0.32, 0.5, 0.68, 0.88, 1.0), 0.93),
    "technology": ("mesh", (0.0, 0.1, 0.28, 0.5, 0.72, 0.9, 1.0), 0.9),
    "clarity": ("asphalt", (0.0, 0.2, 0.5, 0.8, 1.0), 0.97),
    "fusion": ("satin", (0.0, 0.12, 0.32, 0.5, 0.68, 0.88, 1.0), 0.96),
}

RIBBON_PROFILES = {
    "ar": ((0.0, 0.12, 0.34, 0.5, 0.66, 0.88, 1.0), 0.1, 0.92, 0.82),
    "oem": ((0.0, 0.2, 0.5, 0.8, 1.0), 0.16, 0.76, 0.36),
    "minimal": ((0.0, 1.0), 1.0, 1.0, 0.0),
    "tesla": ((0.0, 0.15, 0.85, 1.0), 0.35, 0.78, 0.32),
    "bmw": ((0.0, 0.1, 0.25, 0.5, 0.75, 0.9, 1.0), 0.12, 0.94, 0.7),
    "hyundai": ((0.0, 0.08, 0.28, 0.5, 0.72, 0.92, 1.0), 0.08, 0.9, 0.58),
    "premium": ((0.0, 0.12, 0.32, 0.5, 0.68, 0.88, 1.0), 0.13, 0.85, 0.4),
    "technology": ((0.0, 0.08, 0.24, 0.5, 0.76, 0.92, 1.0), 0.12, 0.95, 0.78),
    "clarity": ((0.0, 0.16, 0.5, 0.84, 1.0), 0.25, 0.84, 0.25),
    "fusion": ((0.0, 0.1, 0.3, 0.5, 0.7, 0.9, 1.0), 0.1, 0.92, 0.55),
}

GUIDE_ART = {
    "ar": (2.75, (28, 166, 206), (105, 248, 255), 0.94),
    "oem": (2.4, (30, 104, 186), (121, 224, 255), 0.85),
    "minimal": (2.15, (25, 96, 172), (109, 227, 255), 0.8),
    "tesla": (2.5, (34, 113, 220), (123, 219, 255), 0.9),
    "bmw": (2.7, (35, 108, 211), (111, 221, 255), 0.92),
    "hyundai": (2.6, (37, 128, 201), (124, 229, 255), 0.88),
    "premium": (2.42, (31, 119, 190), (137, 227, 255), 0.86),
    "technology": (2.78, (30, 166, 211), (114, 247, 255), 0.94),
    "clarity": (2.28, (32, 110, 179), (132, 224, 255), 0.84),
    "fusion": (2.62, (37, 130, 209), (125, 235, 255), 0.91),
}

REFERENCE_SCENES = {
    "ar": (-12.5, 4.6, 18.0, -0.2, 32.0, 2.2),
    "oem": (-12.0, 4.5, 20.0, -0.2, 32.0, 2.0),
    "minimal": (-12.5, 4.6, 19.0, -0.2, 32.0, 1.72),
    "tesla": (-12.8, 4.8, 19.0, -0.2, 33.0, 2.05),
    "bmw": (-12.2, 4.4, 21.0, -0.2, 31.0, 2.28),
    "hyundai": (-12.8, 4.7, 19.0, -0.2, 32.0, 2.15),
    "premium": (-12.8, 4.7, 19.0, -0.2, 32.0, 2.05),
    "technology": (-12.5, 4.6, 18.0, -0.2, 32.0, 2.2),
    "clarity": (-12.0, 4.5, 20.0, -0.2, 32.0, 1.9),
    "fusion": (-12.8, 4.7, 19.0, -0.2, 32.0, 2.15),
}

SPEED_LAYOUTS = {
    "ar": (0.22, 0.46, 0.8, 0.36, 1.0),
    "oem": (0.22, 0.51, 0.76, 0.39, 0.96),
    "minimal": (0.22, 0.52, 0.8, 0.45, 1.02),
    "tesla": (0.22, 0.46, 0.77, 0.39, 0.92),
    "bmw": (0.22, 0.54, 0.79, 0.34, 1.04),
    "hyundai": (0.22, 0.48, 0.76, 0.42, 0.98),
    "premium": (0.24, 0.49, 0.78, 0.4, 1.02),
    "technology": (0.23, 0.45, 0.79, 0.37, 1.04),
    "clarity": (0.23, 0.53, 0.78, 0.43, 1.05),
    "fusion": (0.24, 0.5, 0.79, 0.39, 1.03),
}

CARD_LAYOUTS = {
    "ar": ("corners", 460.0, 296.0, 90.0),
    "oem": ("glass", 440.0, 282.0, 92.0),
    "minimal": ("divider", 420.0, 260.0, 84.0),
    "tesla": ("split", 430.0, 292.0, 94.0),
    "bmw": ("angular", 480.0, 300.0, 96.0),
    "hyundai": ("capsule", 460.0, 288.0, 100.0),
    "premium": ("glass", 500.0, 306.0, 96.0),
    "technology": ("corners", 490.0, 310.0, 94.0),
    "clarity": ("split", 520.0, 306.0, 98.0),
    "fusion": ("capsule", 510.0, 312.0, 96.0),
}


def speed_positions(choice, x, y, w, h, native):
    if choice not in SPEED_LAYOUTS:
        return (*native, 1.0)
    sx, sy, cx, cy, scale = SPEED_LAYOUTS[choice]
    return x + w * sx, y + h * sy, x + w * cx, y + h * cy, scale


def monitor_columns(choice, panel_x, panel_w):
    # Preserve native column widths (including CPU cores / health widgets).
    detail_w = 474.0
    health_w = panel_w - 32.0 - 10.0 - detail_w
    if choice in ("tesla", "bmw", "hyundai", "premium", "fusion"):
        health_x = panel_x + 16.0
        detail_x = health_x + health_w + 10.0
    else:
        detail_x = panel_x + 16.0
        health_x = detail_x + detail_w + 10.0
    return detail_x, detail_w, health_x, health_w


@lru_cache(maxsize=10)
def reference_card(choice):
    return {
        "ar": (460.0, 182.0),
        "oem": (450.0, 166.0),
        "minimal": (426.0, 158.0),
        "tesla": (448.0, 172.0),
        "bmw": (488.0, 176.0),
        "hyundai": (460.0, 172.0),
        "premium": (482.0, 180.0),
        "technology": (490.0, 182.0),
        "clarity": (492.0, 184.0),
        "fusion": (486.0, 182.0),
    }[choice]


@lru_cache(maxsize=10)
def reference_speed(choice):
    # speed / set / speed limit positions, open instrument composition.
    return {
        "ar": (136.0, 211.0, 148.0, 315.0, 307.0, 224.0),
        "oem": (140.0, 208.0, 150.0, 318.0, 306.0, 225.0),
        "minimal": (126.0, 211.0, 139.0, 316.0, 310.0, 225.0),
        "tesla": (128.0, 207.0, 144.0, 315.0, 304.0, 224.0),
        "bmw": (154.0, 210.0, 164.0, 318.0, 322.0, 225.0),
        "hyundai": (140.0, 210.0, 150.0, 318.0, 306.0, 224.0),
        "premium": (140.0, 210.0, 148.0, 318.0, 302.0, 224.0),
        "technology": (135.0, 208.0, 143.0, 315.0, 300.0, 224.0),
        "clarity": (138.0, 212.0, 145.0, 320.0, 299.0, 224.0),
        "fusion": (142.0, 210.0, 150.0, 317.0, 304.0, 224.0),
    }.get(choice)


def compact_route_box(choice, panel_x, panel_w, height):
    # A compact navigation card occupies the same reserved information region.
    _, target_w, target_h, _ = CARD_LAYOUTS[choice]
    width = min(panel_w - 40.0, target_w)
    card_h = min(height - 48.0, target_h)
    return panel_x + panel_w - width - 22.0, (height - card_h) * 0.5, width, card_h


def card_spec(choice):
    return CARD_LAYOUTS[choice]


def ribbon_bands(choice):
    return RIBBON_PROFILES[choice][0] if choice in RIBBON_PROFILES else ()


def ribbon_color(choice, layer, native, accent, u):
    """Only decorative backing or ordinary path body; no semantic recoloring."""
    import math

    if choice not in RIBBON_PROFILES or choice == "minimal":
        return native
    _, edge, core, mix = RIBBON_PROFILES[choice]
    u = max(0.0, min(1.0, u))
    v = 1.0 - abs(2.0 * u - 1.0)
    if choice == "ar":
        glow = v**0.65
    elif choice == "bmw":
        glow = min(1.0, v * 2.0) * 0.75 + v * 0.25
    elif choice == "tesla":
        glow = min(1.0, v * 3.0)
    elif choice == "hyundai":
        glow = math.sin(math.pi * u) ** 0.65
    else:
        glow = v * v * (3.0 - 2.0 * v)
    if layer == "body":
        # Keep the ordinary path's original hue and central opacity.
        # The other path strips, metrics, warnings and follow marker are native.
        return (*native[:3], round(native[3] * (0.88 + 0.12 * glow)))
    amount = mix * (0.45 + 0.55 * glow)
    rgb = tuple(round(a * (1.0 - amount) + b * amount) for a, b in zip(native[:3], accent[:3]))
    return (*rgb, round(native[3] * (edge + (core - edge) * glow)))


@lru_cache(maxsize=4096)
def material_vertex(choice, rgb, alpha, t, u):
    import math

    t = max(0.0, min(1.0, t))
    u = max(0.0, min(1.0, u))
    spec = MATERIALS.get(choice)
    if spec is None:
        return (*rgb, alpha)
    kind, _, opacity = spec
    fade = min(1.0, t / 0.12, (1.0 - t) / 0.24)
    fade = fade * fade * (3.0 - 2.0 * fade)
    center = 1.0 - abs(2.0 * u - 1.0)
    if kind == "mesh":
        gain = 0.43 + 0.40 * center
    elif kind == "asphalt":
        gain = 0.82 + 0.18 * center + 0.035 * math.sin(t * 71.0) * math.sin(t * 29.0)
    elif kind == "matte":
        gain = 0.92
    elif kind == "satin":
        gain = 0.58 + 0.46 * center**2 + 0.10 * math.sin(math.pi * t)
    elif kind == "silk":
        gain = 0.55 + 0.55 * math.sin(math.pi * u) ** 0.7
    else:
        gain = 0.0
    return (*[max(0, min(255, round(c * gain))) for c in rgb], round(max(0, min(255, alpha * fade * opacity))))


def guide_art(choice):
    return GUIDE_ART.get(choice)


@lru_cache(maxsize=4096)
def path_art_opacity(choice, u, t):
    # Opacity, not a drivable width. The forward endpoints never move.
    u = max(0.0, min(1.0, u))
    t = max(0.0, min(1.0, t))
    edge = 1.0 - abs(2.0 * u - 1.0)
    fade = min(1.0, t / 0.08, (1.0 - t) / 0.12)
    peak = {
        "ar": 170,
        "oem": 148,
        "minimal": 128,
        "tesla": 168,
        "bmw": 162,
        "hyundai": 155,
        "premium": 152,
        "technology": 174,
        "clarity": 145,
        "fusion": 164,
    }[choice]
    return round(peak * edge ** (0.35 if choice == "tesla" else 0.65) * max(0.0, fade))


def visible_arrow_spans(start, end, ego_front):
    """Decorative chevrons fit ahead of ego, within the existing path only."""
    import math

    if not all(math.isfinite(v) for v in (start, end, ego_front)):
        return ()
    a = max(start + 0.35, ego_front + 0.9)
    b = end - 0.65
    length = b - a
    if length < 1.65:
        return ()
    count = min(3, max(1, int(length / 4.2)))
    step = length / (count + 1.0)
    size = min(2.5, max(1.1, step * 0.72))
    return tuple(
        (a + step * (i + 1) - size * 0.5, a + step * (i + 1) + size * 0.5)
        for i in range(count)
        if a <= a + step * (i + 1) - size * 0.5 and a + step * (i + 1) + size * 0.5 <= b
    )


@lru_cache(maxsize=1)
def ar_grid_segments():
    """Decorative normalized screen-space lattice, never scene geometry."""
    result = []
    # Side-only holographic HUD panels. Stop before the actual central roadway.
    for mirror in (False, True):

        def add(x, y, xx, yy, alpha):
            if mirror:
                x, xx = 1.0 - x, 1.0 - xx
            result.append((x, y, xx, yy, alpha))

        for j in range(9):
            u = j / 8.0
            add(0.015 + 0.29 * u, 0.04 + 0.15 * u, 0.015 + 0.29 * u, 0.95 - 0.48 * u, round(55 - 24 * u))
        for j in range(8):
            v = j / 7.0
            add(0.015, 0.04 + 0.91 * v, 0.305, 0.19 + 0.28 * v, round(36 + 15 * (1 - v)))
        for j in range(5):
            u = j / 4.0
            add(0.015 + 0.29 * u, 0.04 + 0.15 * u, 0.305, 0.47, 24)
    return tuple(result)


def ar_outline_allowed(vehicle):
    # Same native vehicle, same dimensions and orientation. Never add a
    # second target, or mask primary/cut-in/risk coloring.
    return (
        bool(getattr(vehicle, "source", ""))
        and not getattr(vehicle, "primary", False)
        and not getattr(vehicle, "cut_in", False)
        and getattr(vehicle, "confidence", 0.0) >= 0.5
    )


def valid_route(navi, now):
    status = getattr(navi, "status", None)
    route = getattr(navi, "route", None)
    return bool(
        fresh(status, now, STATUS_TTL_S)
        and status.guidance_active
        and status.route_present
        and not status.off_route
        and (fresh(route, now, ROUTE_TTL_S) or fresh(getattr(navi, "current", None), now, LIVE_TTL_S))
    )


def fresh(item, now, ttl):
    try:
        age = now - item.meta.received_mono_s
        return 0 <= age < ttl
    except (AttributeError, TypeError, ValueError):
        return False


PROFILES = {
    "ar": (150, 0.18, 0.12, 150, "circuit"),
    "oem": (168, 0.20, 0.11, 112, "arc"),
    "minimal": (30, 0.09, 0.04, 60, "line"),
    "tesla": (100, 0.11, 0.07, 84, "line"),
    "bmw": (164, 0.17, 0.13, 144, "angle"),
    "hyundai": (42, 0.13, 0.10, 105, "pixel"),
    "premium": (185, 0.22, 0.15, 145, "metal"),
    "technology": (160, 0.17, 0.13, 175, "circuit"),
    "clarity": (174, 0.14, 0.10, 105, "split"),
    "fusion": (168, 0.21, 0.14, 155, "angle"),
}


@lru_cache(maxsize=20)
def material_ops(theme, role):
    """Panel-relative rectangles and strokes; no vehicle or warning semantics."""
    if theme not in PROFILES or role not in ("instrument", "route"):
        return ()
    opacity, top, bottom, accent, kind = PROFILES[theme]
    ops = [
        ("gradient", 0.03, 0.03, 0.94, 0.94, opacity),
        ("shine", 0.05, 0.055, 0.90, top, round(accent * 0.22)),
        ("shadow", 0.05, 0.96 - bottom, 0.90, bottom, round(opacity * 0.50)),
    ]
    if kind == "line":
        ops.append(("line", 0.12, 0.96, 0.88, 0.96, 1.0, accent))
    elif kind == "arc":
        ops.extend(
            ("line", 0.04 + j * 0.019, 0.20 + j * 0.04, 0.04 + j * 0.019, 0.76 - j * 0.025, 1.4, accent - j * 18)
            for j in range(4)
        )
        ops.append(("line", 0.08, 0.06, 0.88, 0.06, 1.0, accent))
    elif kind == "circuit":
        for j in range(4):
            x = 0.065 + j * 0.032
            ops.append(("line", x, 0.075, x + 0.017, 0.075, 1.6, accent))
            ops.append(("line", 1 - x, 0.925, 1 - x - 0.017, 0.925, 1.6, accent))
        ops.extend((("line", 0.05, 0.13, 0.05, 0.38, 2.0, accent), ("line", 0.95, 0.62, 0.95, 0.87, 2.0, accent)))
    elif kind == "pixel":
        for j in range(5):
            ops.append(("shine", 0.07 + j * 0.041, 0.065, 0.019, 0.022, accent - j * 12))
            ops.append(("shine", 0.91 - j * 0.041, 0.913, 0.019, 0.022, accent - j * 12))
    elif kind == "metal":
        for j in range(4):
            ops.append(("line", 0.09, 0.07 + j * 0.025, 0.91, 0.07 + j * 0.025, 1.0, max(18, accent - j * 26)))
        ops.append(("line", 0.12, 0.94, 0.88, 0.94, 1.5, accent))
    elif kind == "split":
        ops.extend((("line", 0.06, 0.06, 0.94, 0.06, 2.0, accent), ("line", 0.06, 0.94, 0.94, 0.94, 2.0, accent)))
    elif kind == "angle":
        for j in range(3):
            x = 0.06 + j * 0.027
            ops.extend(
                (
                    ("line", x, 0.27, x + 0.065, 0.065, 2.0, accent - j * 28),
                    ("line", 1 - x, 0.73, 1 - x - 0.065, 0.935, 2.0, accent - j * 28),
                )
            )
    return tuple(ops)


def draw_material(rl, theme, role, x, y, w, h, panel, accent):
    if w <= 0 or h <= 0:
        return
    if role == "route" and theme in signature.SIGNATURES:
        signature.draw_panel(rl, theme, x, y, w, h)
        return
    # Flat bounded draw cost, no texture allocation or shader changes.
    for op in material_ops(theme, role):
        kind = op[0]
        if kind == "line":
            _, a, b, c, d, thick, alpha = op
            rl.draw_line_ex(
                rl.Vector2(x + w * a, y + h * b), rl.Vector2(x + w * c, y + h * d), thick, rl.Color(*accent[:3], alpha)
            )
        else:
            _, a, b, c, d, alpha = op
            xx, yy, ww, hh = round(x + w * a), round(y + h * b), max(1, round(w * c)), max(1, round(h * d))
            if kind == "gradient":
                rgb = tuple(min(255, v + 8) for v in panel[:3])
                rl.draw_rectangle_gradient_v(
                    xx, yy, ww, hh, rl.Color(*rgb, alpha), rl.Color(*panel[:3], max(0, alpha - 65))
                )
            elif kind == "shine":
                rl.draw_rectangle_gradient_v(xx, yy, ww, hh, rl.Color(*accent[:3], alpha), rl.Color(*accent[:3], 0))
            else:
                rl.draw_rectangle_gradient_v(xx, yy, ww, hh, rl.Color(0, 0, 0, 0), rl.Color(0, 0, 0, alpha))


@lru_cache(maxsize=96)
def route_ops(theme, x, y, w, h):
    if theme not in signature.SIGNATURES or w < 360 or h < 150:
        return ()
    kind, rgb, base = signature.SIGNATURES[theme]
    ops = []

    def line(a, b, c, d, t=1.5, alpha=180):
        ops.append(("line", x + a, y + b, x + c, y + d, t, rgb, alpha))

    def chain(points, t=2.0, alpha=180):
        for a, b in zip(points, points[1:]):
            line(*a, *b, t, alpha)

    # Footer is the existing remaining-distance/time row, never new values.
    ops.append(("round", x + 20, y + h - 46, w - 40, 32, 10, base, 210))
    if kind == "jewel":
        ops.extend(
            (
                ("ring", x + 59, y + 54, 42.0, 46.0, 0.0, 360.0, rgb, 110),
                ("ring", x + 59, y + 54, 44.0, 45.0, 210.0, 310.0, (248, 222, 170), 220),
            )
        )
        line(27, h - 44, w - 27, h - 44, 1.0, 110)
    elif kind == "scan":
        for pts in (
            ((17, 39), (17, 13), (43, 13)),
            ((77, 13), (103, 13), (103, 39)),
            ((17, 71), (17, 97), (43, 97)),
            ((77, 97), (103, 97), (103, 71)),
        ):
            chain(pts, 2.5, 210)
        for j in range(3):
            line(w - 58 + j * 12, h - 39, w - 54 + j * 12, h - 29, 2.0, 125)
    elif kind == "swept":
        chain(((19, 97), (12, 79), (26, 13), (99, 13)), 4.0, 165)
        line(26, 18, 96, 18, 1.0, 90)
        line(26, h - 15, w * 0.52, h - 15, 2.0, 150)
    elif kind == "pixel":
        for a, b in ((16, 17), (27, 17), (16, 28), (94, 17), (94, 28), (16, 86), (27, 86), (94, 86)):
            ops.append(("rect", x + a, y + b, 5, 5, rgb, 180))
        for j in range(4):
            ops.append(("rect", x + w - 66 + j * 10, y + h - 33, 5, 5, rgb, 115))
    elif kind == "facet":
        chain(((17, 32), (34, 13), (87, 13), (103, 31)), 2.0, 195)
        chain(((17, 79), (34, 97), (87, 97), (103, 79)), 2.0, 195)
        line(26, h - 16, w - 26, h - 16, 1.0, 105)
    else:
        line(104, 18, 104, 94, 1.0, 90)
        line(26, h - 15, w - 26, h - 15, 1.0, 65)
    return tuple(ops)


def draw_route_trim(rl, theme, x, y, w, h):
    signature.draw_ops(rl, route_ops(theme, x, y, w, h))
