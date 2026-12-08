# Display artwork adapted from FANHAOHSIANG/carrotMAC-HUD at c7632dcdbf9e51f6f779b164dc89d84d0f6251ee.
"""Shade measured C4 geometry using the reference HUD materials."""

from dataclasses import replace
import math
import pyray as rl
from cluster_config import EGO_FORWARD_M
from cluster_scene import Vec3, MeshStrip, ClusterScene, PATH_BODY_LAYER_M
import c4_hud_art as art


def road_material(choice, scene: ClusterScene, state, theme) -> ClusterScene:
    # Only shade the span of BOTH existing model road edges, without extrapolation.
    from cluster_scene import (
        strip_between_model_lines,
        longitudinal_render_distance_scale,
        DRIVE_VIEW_ROAD_START_M,
        ROAD_FAR_M,
    )

    left, right = state.left_road_edge_points, state.right_road_edge_points
    if (
        len(left) < 2
        or len(right) < 2
        or not all(
            math.isfinite(v) and v >= 0.5 for v in (state.left_road_edge_confidence, state.right_road_edge_confidence)
        )
    ):
        return scene
    if any(not math.isfinite(p.forward_m) or not math.isfinite(p.lateral_m) for p in (*left, *right)):
        return scene
    if any(a.forward_m >= b.forward_m for points in (left, right) for a, b in zip(points, points[1:])):
        return scene
    rgb = theme.road
    alpha = 160 if choice == "ar" else 230 if choice != "minimal" else 90
    floor = strip_between_model_lines(
        left,
        right,
        state.left_road_edge_lateral_shift_m,
        state.right_road_edge_lateral_shift_m,
        DRIVE_VIEW_ROAD_START_M,
        ROAD_FAR_M,
        48,
        (*rgb, alpha),
        -0.035,
        longitudinal_scale=longitudinal_render_distance_scale(state),
        extend_before_model=False,
    )
    if floor is None:
        return scene
    return replace(scene, road_surface=floor)


def draw_surface(choice, strip: MeshStrip) -> None:
    spec = art.MATERIALS[choice]
    n = min(len(strip.left), len(strip.right))
    if n < 2:
        return
    kind, bands, _ = spec
    if kind == "void":
        return

    def point(i, u):
        a, b = strip.left[i], strip.right[i]
        return Vec3(a.x + (b.x - a.x) * u + strip.x_offset_m, a.y + (b.y - a.y) * u, a.z + (b.z - a.z) * u)

    def vertex(i, u):
        p = point(i, u)
        rl.rl_color4ub(*art.material_vertex(choice, strip.color[:3], strip.color[3], i / (n - 1), u))
        rl.rl_vertex3f(p.x, p.y, p.z)

    rl.rl_disable_backface_culling()
    try:
        rl.rl_begin(rl.RL_TRIANGLES)
        try:
            for i in range(n - 1):
                for a, b in zip(bands, bands[1:]):
                    for j, u in ((i, a), (i, b), (i + 1, b), (i, a), (i + 1, b), (i + 1, a)):
                        vertex(j, u)
        finally:
            rl.rl_end()
        # AR mesh material: faint short cross strokes inside the known
        # surface only. No vertical obstacles, extra lane lines or path arrows.
        if kind == "mesh":
            rl.rl_begin(rl.RL_LINES)
            try:
                for i in range(3, n - 3, 4):
                    alpha = round(30 * min(1.0, i / 8.0, (n - 1 - i) / 8.0))
                    for a, b in ((0.14, 0.21), (0.43, 0.57), (0.79, 0.86)):
                        rl.rl_color4ub(61, 190, 209, alpha)
                        for u in (a, b):
                            p = point(i, u)
                            rl.rl_vertex3f(p.x, p.y, p.z + 0.002)
            finally:
                rl.rl_end()
    finally:
        rl.rl_enable_backface_culling()


def draw_ribbon(choice, strip: MeshStrip, layer: str, accent: tuple) -> None:
    bands = art.ribbon_bands(choice)
    n = min(len(strip.left), len(strip.right))
    if choice in ("original", "minimal") or not bands or n < 2 or len(strip.color) != 4:
        return
    # Subdivide the *existing* mesh in width only. Keep degenerate
    # separators intact so native dashed markings never become solid.
    colors = {u: art.ribbon_color(choice, layer, strip.color, accent, u) for u in bands}

    def vertex(i, u):
        a, b = strip.left[i], strip.right[i]
        rl.rl_color4ub(*colors[u])
        rl.rl_vertex3f(a.x + (b.x - a.x) * u + strip.x_offset_m, a.y + (b.y - a.y) * u, a.z + (b.z - a.z) * u)

    rl.rl_disable_backface_culling()
    try:
        rl.rl_begin(rl.RL_TRIANGLES)
        try:
            for i in range(n - 1):
                # Native strip separators collapse to zero width. The
                # connecting segment between two collapsed rows has no area.
                if strip.left[i] == strip.right[i] and strip.left[i + 1] == strip.right[i + 1]:
                    continue
                for a, b in zip(bands, bands[1:]):
                    for j, u in ((i, a), (i, b), (i + 1, b), (i, a), (i + 1, b), (i + 1, a)):
                        vertex(j, u)
        finally:
            rl.rl_end()
    finally:
        rl.rl_enable_backface_culling()


def draw_path(strip: MeshStrip, choice: str) -> None:
    n = min(len(strip.left), len(strip.right))
    if n < 2:
        return
    width, tint, _, _ = art.guide_art(choice)
    bands = (0.0, 0.07, 0.19, 0.5, 0.81, 0.93, 1.0)

    # Decorative ribbon centered on the existing planned-path shadow,
    # not a sensed lane or a drivable-space estimate. No forward extension.
    def vertex(i, u):
        a, b = strip.left[i], strip.right[i]
        q = 0.5 + (u - 0.5) * width
        # The luminous shoulders are part of the path artwork, not lanes.
        rim = 0.19 <= u <= 0.20 or 0.80 <= u <= 0.81
        color = tuple(min(255, c + (28 if rim else 0)) for c in tint)
        alpha = art.path_art_opacity(choice, u, i / (n - 1))
        if 0.19 <= u <= 0.81 and 0 < i < n - 1:
            alpha = min(235, round(alpha * 1.24))
        rl.rl_color4ub(*color, min(255, round(alpha * (1.18 if rim else 1.05))))
        rl.rl_vertex3f(a.x + (b.x - a.x) * q + strip.x_offset_m, a.y + (b.y - a.y) * q, -0.012)

    rl.rl_disable_backface_culling()
    try:
        rl.rl_begin(rl.RL_TRIANGLES)
        try:
            for i in range(n - 1):
                for a, b in zip(bands, bands[1:]):
                    for j, u in ((i, a), (i, b), (i + 1, b), (i, a), (i + 1, b), (i + 1, a)):
                        vertex(j, u)
        finally:
            rl.rl_end()
    finally:
        rl.rl_enable_backface_culling()


def draw_chevrons(strip: MeshStrip, choice: str) -> None:
    from bisect import bisect_right

    n = min(len(strip.left), len(strip.right))
    if n < 2:
        return
    ys = tuple((a.y + b.y) * 0.5 for a, b in zip(strip.left[:n], strip.right[:n]))
    if any(not math.isfinite(v) for v in ys) or any(a >= b for a, b in zip(ys, ys[1:])):
        return
    width, _, accent, opacity = art.guide_art(choice)

    def point(y, u):
        i = min(n - 2, max(0, bisect_right(ys, y) - 1))
        t = (y - ys[i]) / (ys[i + 1] - ys[i])
        q = 0.5 + (u - 0.5) * width
        a, b = strip.left[i], strip.right[i]
        c, d = strip.left[i + 1], strip.right[i + 1]
        x0 = a.x + (b.x - a.x) * q
        x1 = c.x + (d.x - c.x) * q
        # interpolate BOTH axes, following the native curve
        y0 = a.y + (b.y - a.y) * q
        y1 = c.y + (d.y - c.y) * q
        return Vec3(x0 + (x1 - x0) * t + strip.x_offset_m, y0 + (y1 - y0) * t, PATH_BODY_LAYER_M + 0.009)

    # Draw below native path metrics, follow distance marker and highlights.
    # These repeated chevrons decorate a current model path only; they never
    # express turn/lane-change instructions or extend beyond its endpoint.
    rl.rl_disable_backface_culling()
    try:
        rl.rl_begin(rl.RL_TRIANGLES)
        try:
            for near, far in art.visible_arrow_spans(ys[0], ys[-1], EGO_FORWARD_M):
                middle = near + (far - near) * 0.43
                inner = near + (far - near) * 0.70
                shape = ((near, 0.18), (middle, 0.5), (near, 0.82), (inner, 0.82), (far, 0.5), (inner, 0.18))
                p = tuple(point(y, u) for y, u in shape)
                for i in (0, 1, 5, 1, 4, 5, 1, 2, 3, 1, 3, 4):
                    rl.rl_color4ub(*accent, round(245 * opacity))
                    rl.rl_vertex3f(p[i].x, p[i].y, p[i].z)
        finally:
            rl.rl_end()
    finally:
        rl.rl_enable_backface_culling()
