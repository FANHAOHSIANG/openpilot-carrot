# Display geometry adapted from FANHAOHSIANG/carrotMAC-HUD, c7632dcdbf9e51f6f779b164dc89d84d0f6251ee.
"""Distinct, bounded HUD design languages; no vehicle I/O, logos or fake telemetry.

The rings are unnumbered decorative bezels, not speed/fuel/ADAS gauges.
Only existing native labels supply values. Geometry is cached and drawn before
text; no shaders, frame textures, external images or model inference are added.
"""

from functools import lru_cache
import math

SIGNATURES = {
    "premium": ("jewel", (224, 178, 101), (18, 15, 12)),
    "technology": ("scan", (64, 215, 233), (4, 17, 24)),
    "bmw": ("swept", (84, 154, 239), (8, 16, 30)),
    "hyundai": ("pixel", (128, 218, 200), (8, 23, 26)),
    "tesla": ("open", (212, 222, 232), (15, 18, 22)),
    "clarity": ("editorial", (218, 221, 222), (13, 17, 20)),
    "fusion": ("facet", (175, 159, 221), (19, 16, 31)),
}


@lru_cache(maxsize=64)
def instrument_ops(choice):
    """Fixed 1920x480 design-space left instrument area (not road geometry)."""
    if choice not in SIGNATURES:
        return ()
    kind, accent, base = SIGNATURES[choice]
    ops = []

    def line(a, b, c, d, width=1.0, alpha=180, rgb=accent):
        ops.append(("line", a, b, c, d, width, rgb, alpha))

    def ring(x, y, r, t, start, end, alpha=200, rgb=accent):
        ops.append(("ring", x, y, r - t, r, start, end, rgb, alpha))

    def rect(x, y, w, h, rgb=base, alpha=220):
        ops.append(("rect", x, y, w, h, rgb, alpha))

    def gradient(x, y, w, h, rgb=accent, alpha=45):
        ops.append(("gradient", x, y, w, h, rgb, alpha))

    def panel(x, y, w, h, r=14, alpha=230):
        ops.append(("round", x, y, w, h, r, base, alpha))

    def chain(points, width=2.0, alpha=190, rgb=accent):
        for a, b in zip(points, points[1:]):
            line(*a, *b, width, alpha, rgb)

    if kind in ("jewel", "scan"):
        # Open-bottom bezel keeps native SET / unit / limit labels unobstructed.
        panel(24, 101, 330, 262, 20 if kind == "jewel" else 7, 130)
        gradient(37, 112, 304, 236, accent, 23 if kind == "jewel" else 31)
        cx, cy = 141.0, 216.0
        if kind == "jewel":
            # Brushed metal bevel: wide dark band, separate bright outer lip
            # and inner shadow. No needle or fabricated gauge value.
            for r, t, alpha in ((120, 10, 45), (116, 15, 120), (115, 2, 245), (109, 5, 105), (103, 2, 210)):
                ring(cx, cy, r, t, 140, 400, alpha)
            for start, end, alpha in ((148, 202, 180), (224, 262, 230), (307, 350, 165)):
                ring(cx, cy, 114, 3, start, end, alpha, (255, 226, 168))
            for j in range(27):
                a = math.radians(140 + j * 10)
                rr = 99 if j % 3 else 94
                line(
                    cx + rr * math.cos(a),
                    cy + rr * math.sin(a),
                    cx + 103 * math.cos(a),
                    cy + 103 * math.sin(a),
                    1.4,
                    165,
                )
            line(37, 349, 339, 349, 2.0, 175)
            line(49, 353, 327, 353, 0.8, 65)
            line(276, 119, 337, 119, 2.0, 160)
            line(282, 125, 332, 125, 0.8, 80)
        else:
            ring(cx, cy, 120, 14, 138, 402, 32)
            ring(cx, cy, 115, 11, 138, 402, 65)
            for j in range(18):
                ring(cx, cy, 114, 9, 140 + 15 * j, 150 + 15 * j, 220 if j % 3 else 145)
            ring(cx, cy, 103, 1, 140, 400, 120)
            for side in (0, 1):
                x = 26 if not side else 348
                d = 1 if not side else -1
                chain(((x, 155), (x, 111), (x + d * 46, 111)), 3.0, 230)
                chain(((x, 310), (x, 358), (x + d * 46, 358)), 3.0, 230)
            for j in range(4):
                line(269 + j * 15, 119, 275 + j * 15, 110, 3.0, 185)
    elif kind == "swept":
        panel(25, 103, 328, 260, 5, 150)
        gradient(44, 113, 296, 234, accent, 35)
        # Angular cobalt rails, not the same circular instrument recolored.
        outer = ((95, 104), (39, 210), (26, 250), (85, 360), (348, 360))
        chain(outer, 14.0, 62)
        chain(outer, 9.0, 125)
        chain(outer, 3.0, 245)
        chain(((113, 111), (60, 216), (49, 248), (99, 347), (337, 347)), 2.2, 110)
        line(95, 104, 343, 104, 1.5, 145)
        for j in range(13):
            y = 140 + j * 12
            x = 82 - (y - 140) * 0.27 if y < 244 else 54 + (y - 244) * 0.48
            line(x, y, x + 10, y, 1.4, 170)
        chain(((258, 119), (340, 119), (350, 137)), 2.5, 210)
        for j in range(3):
            line(282 + j * 18, 342, 291 + j * 18, 326, 4.0, 180 - j * 28)
    elif kind == "pixel":
        panel(25, 104, 328, 253, 26, 210)
        gradient(39, 120, 300, 218, accent, 29)
        for y in (112, 349):
            for j in range(21):
                rect(37 + j * 14, y, 9, 7, accent, 150 if j % 4 else 235)
        for row in range(4):
            for col in range(4):
                rect(35 + col * 9, 145 + row * 9, 5, 5, accent, 110 + row * 20)
        line(244, 148, 244, 284, 1.0, 90)
        line(37, 333, 338, 333, 1.0, 65)
        # Pixel blade at the right edge stays outside the limit sign.
        for j in range(5):
            rect(344, 181 + j * 17, 4, 8, accent, 160)
    elif kind == "open":
        # Deliberately no luminous frame: graphite cards and generous empty space.
        panel(26, 109, 212, 185, 23, 205)
        gradient(39, 121, 186, 161, (126, 142, 159), 27)
        panel(255, 164, 95, 120, 19, 155)
        line(42, 355, 335, 355, 1.0, 95)
        line(47, 111, 89, 111, 2.0, 165)
    elif kind == "editorial":
        panel(24, 104, 330, 255, 4, 245)
        rect(25, 104, 7, 255, accent, 210)
        line(43, 120, 337, 120, 1.0, 100)
        line(239, 148, 239, 282, 2.0, 170)
        line(43, 296, 218, 296, 2.0, 120)
        line(43, 350, 337, 350, 1.0, 120)
    else:
        panel(25, 105, 330, 258, 18, 190)
        gradient(43, 123, 292, 222, accent, 32)
        outline = (
            (28, 129),
            (55, 105),
            (328, 105),
            (351, 129),
            (351, 337),
            (328, 362),
            (55, 362),
            (28, 337),
            (28, 129),
        )
        chain(outline, 9.0, 70)
        chain(outline, 4.0, 160)
        chain(outline, 1.4, 235)
        chain(((45, 139), (67, 119), (315, 119), (335, 139)), 1.0, 90)
        chain(((45, 328), (67, 347), (315, 347), (335, 328)), 1.0, 90)
        line(242, 151, 242, 280, 1.5, 90)
    return tuple(ops)


@lru_cache(maxsize=128)
def panel_ops(choice, x, y, w, h):
    """Panel-local ornament; never draws outside the existing navigation/monitor box."""
    if choice not in SIGNATURES or min(w, h) <= 0:
        return ()
    kind, accent, base = SIGNATURES[choice]
    ops = []

    def line(a, b, c, d, width=1.0, alpha=170):
        ops.append(("line", x + w * a, y + h * b, x + w * c, y + h * d, width, accent, alpha))

    # Layered material confined to the panel, beneath native text/map.
    # Keep neutral text backgrounds dark and Tesla deliberately subdued.
    if kind != "editorial" and w >= 200 and h >= 100:
        alpha = {"jewel": 34, "scan": 42, "swept": 36, "pixel": 30, "open": 15, "facet": 35}[kind]
        ops.append(("gradient", x + w * 0.035, y + h * 0.055, w * 0.93, h * 0.87, accent, alpha))
        ops.append(("gradient", x + w * 0.035, y + h * 0.055, w * 0.93, h * 0.085, accent, alpha + 24))
    if kind == "open":
        line(0.04, 0.035, 0.22, 0.035, 2.0, 170)
        line(0.04, 0.97, 0.96, 0.97, 1.0, 95)
    elif kind == "jewel":
        for v in (0.022, 0.043):
            line(0.05, v, 0.95, v, 3.5 if v == 0.022 else 1.2, 205 if v == 0.022 else 100)
        line(0.05, 0.975, 0.95, 0.975, 3.5, 180)
        line(0.017, 0.14, 0.017, 0.86, 1.0, 115)
        line(0.983, 0.14, 0.983, 0.86, 1.0, 115)
    elif kind == "pixel":
        for j in range(10):
            ops.append(
                (
                    "rect",
                    x + w * (0.05 + j * 0.028),
                    y + min(6.0, h * 0.02),
                    w * 0.014,
                    min(4.0, h * 0.015),
                    accent,
                    175,
                )
            )
        for j in range(4):
            ops.append(("rect", x + w * (0.84 + j * 0.028), y + h * 0.94, w * 0.014, min(5.0, h * 0.025), accent, 120))
    elif kind == "swept":
        line(0.018, 0.89, 0.065, 0.035, 4.0, 220)
        line(0.065, 0.035, 0.95, 0.035, 2.0, 160)
        line(0.018, 0.96, 0.70, 0.96, 3.0, 190)
        for j in range(3):
            line(0.80 + j * 0.045, 0.94, 0.825 + j * 0.045, 0.84, 3.0, 200 - j * 30)
    elif kind == "scan":
        for a, b, c, d in (
            (0.018, 0.26, 0.018, 0.04),
            (0.018, 0.04, 0.20, 0.04),
            (0.982, 0.26, 0.982, 0.04),
            (0.982, 0.04, 0.80, 0.04),
            (0.018, 0.74, 0.018, 0.96),
            (0.018, 0.96, 0.20, 0.96),
            (0.982, 0.74, 0.982, 0.96),
            (0.982, 0.96, 0.80, 0.96),
        ):
            line(a, b, c, d, 7.0, 55)
            line(a, b, c, d, 3.0, 235)
    elif kind == "editorial":
        line(0.018, 0.05, 0.018, 0.95, 4.0, 215)
        line(0.04, 0.96, 0.96, 0.96, 1.0, 150)
    else:
        for a, b, c, d in (
            (0.02, 0.12, 0.06, 0.025),
            (0.06, 0.025, 0.94, 0.025),
            (0.94, 0.025, 0.98, 0.12),
            (0.02, 0.88, 0.06, 0.975),
            (0.06, 0.975, 0.94, 0.975),
            (0.94, 0.975, 0.98, 0.88),
        ):
            line(a, b, c, d, 2.0, 205)
    return tuple(ops)


def draw_ops(rl, ops):
    for op in ops:
        kind = op[0]
        if kind == "line":
            _, x, y, xx, yy, t, rgb, a = op
            rl.draw_line_ex(rl.Vector2(x, y), rl.Vector2(xx, yy), t, rl.Color(*rgb, a))
        elif kind == "ring":
            _, x, y, r0, r1, a0, a1, rgb, a = op
            rl.draw_ring(rl.Vector2(x, y), r0, r1, a0, a1, max(4, round((a1 - a0) / 5)), rl.Color(*rgb, a))
        elif kind == "gradient":
            _, x, y, w, h, rgb, a = op
            rl.draw_rectangle_gradient_v(
                round(x), round(y), max(1, round(w)), max(1, round(h)), rl.Color(*rgb, a), rl.Color(*rgb, 0)
            )
        elif kind == "round":
            _, x, y, w, h, r, rgb, a = op
            rl.draw_rectangle_rounded(rl.Rectangle(x, y, w, h), min(1.0, 2 * r / min(w, h)), 12, rl.Color(*rgb, a))
        else:
            _, x, y, w, h, rgb, a = op
            rl.draw_rectangle(round(x), round(y), max(1, round(w)), max(1, round(h)), rl.Color(*rgb, a))


def draw_instrument(rl, choice):
    ops = instrument_ops(choice)
    if not ops:
        return False
    draw_ops(rl, ops)
    return True


def draw_panel(rl, choice, x, y, w, h):
    draw_ops(rl, panel_ops(choice, x, y, w, h))
