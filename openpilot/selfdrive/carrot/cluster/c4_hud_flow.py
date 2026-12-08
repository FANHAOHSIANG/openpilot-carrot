# Display geometry adapted from FANHAOHSIANG/carrotMAC-HUD, c7632dcdbf9e51f6f779b164dc89d84d0f6251ee.
from math import isfinite as finite
from c4_hud_signature import SIGNATURES

MAX_DRAW_CALLS = 400
THEMES = ("ar", "technology", "premium", "bmw", "hyundai", "tesla", "fusion")


def _clip(seg, planes):
    """Clip line against ax+by+c>=0 halfplanes, including a protected center."""
    x, y, xx, yy = seg
    lo, hi = 0.0, 1.0
    for a, b, c in planes:
        p = a * x + b * y + c
        d = a * (xx - x) + b * (yy - y)
        if abs(d) < 1e-12:
            if p < 0:
                return None
        elif d > 0:
            lo = max(lo, -p / d)
        else:
            hi = min(hi, -p / d)
        if lo >= hi:
            return None
    return x + (xx - x) * lo, y + (yy - y) * lo, x + (xx - x) * hi, y + (yy - y) * hi


def _exclude(seg, rect):
    x0, y0, x1, y1 = rect
    inside = _clip(seg, ((1, 0, -x0), (-1, 0, x1), (0, 1, -y0), (0, -1, y1)))
    if inside is None:
        return (seg,)
    x, y, xx, yy = seg
    a, b, c, d = inside
    result = []
    if abs(x - a) + abs(y - b) > 1e-8:
        result.append((x, y, a, b))
    if abs(xx - c) + abs(yy - d) > 1e-8:
        result.append((c, d, xx, yy))
    return tuple(result)


# Mac classic rays and sweep depth progression in driving-panel coordinates.
def streaks_classic(cx, phase, amount, theme, night, right):
    """Screen-space background decoration. No world/road points or fake objects."""
    if theme not in THEMES or not all(map(finite, (cx, phase, amount))):
        return ()
    if not 0.24 < cx < 0.55 or amount <= 0:
        return ()
    amount = min(1.0, amount)
    rgb = SIGNATURES.get(theme, SIGNATURES["technology"])[1]
    cap = 225 * (0.45 if night else 1.0)
    if theme == "tesla":
        cap *= 0.65
    # Fixed current layout regions: never alter instrument, accel, TPMS or cards.
    result = []
    for side in (-1, 1):
        planes = (
            (1, 0, -0.205),
            (-1, 0, right),
            (0, 1, -0.09),
            (0, -1, 0.94),
            (side, 0, -side * cx - 0.072),
            (side, -0.27, -side * cx - 0.072 + 0.27 * 0.34),
        )
        for i in range(12):
            target = (-0.22 if side < 0 else 1.22, -0.32 + i * 0.158)
            for j in range(2):
                u = (phase + i * 0.073 + j * 0.5) % 1.0
                start = 0.12 + 0.84 * u
                end = min(1.2, start + 0.24 + 0.25 * u * amount)
                seg = tuple(v for t in (start, end) for v in (cx + (target[0] - cx) * t, 0.34 + (target[1] - 0.34) * t))
                seg = _clip(seg, planes)
                if seg is None:
                    continue
                alpha = round(cap * amount * min(1.0, u * 9.0, (1.0 - u) * 9.0))
                if alpha <= 0:
                    continue
                thick = (1.4 + 5.5 * u * amount) if i % 3 == 0 else (0.9 + 2.5 * u * amount)
                # No full-screen bloom. Limited halo, mid and bright core.
                for width, gain in ((thick + 12.0, 0.10), (thick + 4.0, 0.26), (thick, 1.0)):
                    result.append((*seg, width, rgb, round(alpha * gain)))
    return tuple(result[:MAX_DRAW_CALLS])


def particle_segment(cx, side, lane, u, amount, right):
    """One persistent ray, projected from decreasing depth. No vertical drift.

    Dimensionless depth is decorative, never a measured distance. The bright
    head is nearer than its tail. Perspective alone makes near streaks longer
    and faster. Both ends leave the viewport before the particle respawns.
    """
    edge = 0.195 if side < 0 else right
    target_y = (-0.16, 0.02, 0.19, 0.37, 0.56, 0.76, 0.99, 1.23)[lane]
    z = 4.0 - 3.8 * u
    head = 1.0 / z
    tail = 1.0 / (z + 0.42 + 0.36 * amount)
    dx, dy = edge - cx, target_y - 0.34
    return (cx + dx * tail, 0.34 + dy * tail, cx + dx * head, 0.34 + dy * head), head


def streaks(cx, phase, amount, theme, night, right):
    """Continuous rearward background flow; native information stays protected."""
    if theme not in THEMES or not all(map(finite, (cx, phase, amount))):
        return ()
    if not 0.24 < cx < 0.55 or amount <= 0:
        return ()
    amount = min(1.0, amount)
    rgb = SIGNATURES.get(theme, SIGNATURES["technology"])[1]
    cap = 225 * (0.45 if night else 1.0)
    if theme == "tesla":
        cap *= 0.65
    # Same protected layout as the baseline. Direction is fixed per ray:
    # no sine in Y, no row hopping, and no opacity pulse at a fixed position.
    result = []
    for side in (-1, 1):
        planes = (
            (1, 0, -0.205),
            (-1, 0, right),
            (0, 1, -0.09),
            (0, -1, 0.94),
            (side, 0, -side * cx - 0.072),
            (side, -0.27, -side * cx - 0.072 + 0.27 * 0.34),
        )
        for i in range(8):
            for j in range(2):
                # Staggered births avoid a global flash or a vertical wave.
                u = (phase + i * 0.38196601125 + j * 0.5 + (0.173 if side > 0 else 0.0)) % 1.0
                raw, near = particle_segment(cx, side, i, u, amount, right)
                x, y, xx, yy = raw
                brightness = min(1.0, max(0.0, (near - 0.16) / 0.70))
                alpha = cap * amount * brightness
                if alpha < 1.0:
                    continue
                thick = 0.9 + 4.5 * min(1.0, near) * amount
                if theme == "tesla":
                    thick *= 0.72
                # Tapered tail and bright moving head, with bounded local halo.
                for lo, hi, gain, scale in ((0.0, 0.55, 0.42, 0.60), (0.55, 1.0, 1.0, 1.0)):
                    seg = _clip((x + (xx - x) * lo, y + (yy - y) * lo, x + (xx - x) * hi, y + (yy - y) * hi), planes)
                    if seg is None:
                        continue
                    for width, glow in (
                        (thick * scale + 10.0, 0.10),
                        (thick * scale + 3.0, 0.26),
                        (thick * scale, 1.0),
                    ):
                        a = round(alpha * gain * glow)
                        if a:
                            result.append((*seg, width, rgb, a))
    # Fixed upper bound retained; tests ensure normal layouts do not hit it.
    return tuple(result[:MAX_DRAW_CALLS])


def monitor_safe_segments(segments, regions, width, height):
    """Clip complete stroke width/halo out of transparent native monitor gauges.

    Source geometry and phase are unchanged; returned fragments retain color and
    thickness. Regions are actual renderer design positions, not sensed objects.
    """
    if min(width, height) <= 0:
        return ()
    result = []
    for x, y, xx, yy, thick, rgb, alpha in segments:
        # draw_line_ex uses this pixel thickness; pad the mask for the full halo.
        radius = thick * height / 480.0 / 2.0 + 1.0
        pieces = ((x, y, xx, yy),)
        for l, t, r, b in regions:
            rect = ((l - radius) / width, (t - radius) / height, (r + radius) / width, (b + radius) / height)
            pieces = tuple(q for piece in pieces for q in _exclude(piece, rect))
        result.extend((*q, thick, rgb, alpha) for q in pieces)
    # Splitting may add fragments. Decorative work stays bounded.
    return tuple(result[:MAX_DRAW_CALLS])
