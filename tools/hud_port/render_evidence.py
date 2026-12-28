"""Offline C4 native renderer checks. No vehicle, sockets, or live Params input."""

import argparse
import hashlib
import io
import json
import os
from collections import defaultdict
from dataclasses import replace
from pathlib import Path
import sys
import time
from unittest.mock import patch

from PIL import Image, ImageChops
import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "openpilot/selfdrive/carrot/cluster")]
import cluster_renderer as native
from cluster_system_monitor import SystemStats
from cluster_live import standby_state
from cluster_models import ClusterAlert, DetectedVehicle, NaviGuidanceInfo, NaviItemMeta, NaviLiveState, NaviStatusInfo, TpmsInfo
from c4_hud_style import Appearance, STYLES
from openpilot.selfdrive.carrot import signal_mode

FIXTURE = Path(__file__).parent / "fixtures/hud-anonymous-guard-traces.json"
ALERT = ClusterAlert("離線警示", "請注意前方", size=2)
PROBE = "繁體中文導航車道速限煞車電量剩餘距離資訊綜合右轉竹北交流道" + ALERT.text1 + ALERT.text2


class Clock:
    now = 100.0

    def monotonic(self):
        return self.now

    def localtime(self, *args):
        return time.gmtime(1733644800)

    def __getattr__(self, name):
        return getattr(time, name)


def image(data):
    return Image.open(io.BytesIO(data)).convert("RGB")


def luma(frame):
    # Weighted RGB code values (Rec. 709 coefficients), not panel brightness in nits.
    rgb = np.asarray(frame, dtype=np.float32)
    return rgb[:, :, 0] * 0.2126 + rgb[:, :, 1] * 0.7152 + rgb[:, :, 2] * 0.0722


def recorded_state(base, data, row, now):
    speed, accel, bits = row
    f = {key: bool(bits & (1 << i)) for i, key in enumerate(data["bit_names"])}
    return replace(
        base,
        speed_kph=speed * 3.6,
        display_speed_kph=speed * 3.6,
        accel_mps2=accel,
        onroad=f["onroad"],
        gear_text="D" if f["drive"] else None,
        c4_received=now,
        c4_fresh_until=now + 0.25 if f["fresh_all"] and f["can_valid"] else now,
        road_edge_filter_active=f["fresh_all"],
        left_signal=f["left_signal"],
        right_signal=f["right_signal"],
        left_blindspot=f["left_blindspot"],
        right_blindspot=f["right_blindspot"],
        ego_brake_lights=f["brake_lamps"] or f["brake_pressed"],
        longitudinal_plan_fcw=f["plan_fcw"],
        longitudinal_plan_should_stop=f["plan_stop"],
        hard_brake_predicted=f["hard_brake"],
        should_stop=f["model_stop"],
        lane_change_phase="active" if f["lane_change"] else "off",
        alert=ALERT if f["visible_alert"] else None,
    )


def run(out):
    out.mkdir(parents=True, exist_ok=True)
    os.environ["EV6_WEATHER_NO_FETCH"] = "1"
    clock = Clock()
    r = native.ClusterUiRenderer(width=1920, height=462, theme_mode="dark", screen_mode=5, language="zh-TW")
    # Offline fixtures supply no signal-assistance service or indicator diagnostics.
    r.show_indicator_info = False
    base = replace(
        standby_state(),
        onroad=True,
        gear_text="D",
        speed_kph=68.0,
        display_speed_kph=68.0,
        accel_mps2=2.2,
        ego_brake_lights=False,
        road_edge_filter_active=True,
    )
    report = {"size": [1920, 462], "recorded_guard_starts": {}, "synthetic_protected_checks": 0}
    timing = defaultdict(list)
    r.open(hidden=True)
    try:
        font = r._font_for_text(PROBE)
        glyphs = {font.glyphs[i].value for i in range(font.glyphCount) if font.recs[i].width > 0}
        missing = set(map(ord, PROBE)) - glyphs
        assert not missing, sorted(map(chr, missing))
        for label in ("測速提醒", "區間測速"):
            font = r._font_for_text(label)
            for char in label:
                index = native.rl.get_glyph_index(font, ord(char))
                assert font.glyphs[index].value == ord(char)
                rect = font.recs[index]
                assert 0 <= rect.x < rect.x + rect.width <= font.texture.width
                assert 0 <= rect.y < rect.y + rect.height <= font.texture.height
        report["atlas_probe"] = PROBE + "測速提醒區間測速"
        stats = SystemStats()  # Offline fixtures have no device health sample.
        with (
            patch.object(native, "time", clock),
            patch.object(r._system_stats, "sample", return_value=stats),
            patch.object(signal_mode, "_next_read", float("inf")),
        ):

            def capture(state):
                return r.render_to_png_bytes(state)

            for _ in range(3):
                capture(base)
            original = image(capture(base))
            for style, label in enumerate(STYLES):
                state = replace(base, c4_appearance=Appearance(style))
                (out / f"synthetic-{label}.png").write_bytes(capture(state))
                assert not r._c4_gate.active
                assert ImageChops.difference(original, image(capture(base))).getbbox() is None
            base_path = out / "pre-port.png"
            assert base_path.is_file(), "Run render_reference.py on the baseline first"
            # Check both complete frames. The original reference has no steering
            # badge, while the Long Test fixture must show its exact "--" state.
            with patch.object(r, "_draw_steering_source") as badge:
                legacy = image(capture(base))
                badge.assert_called_once_with(base, 5)
            baseline = Image.open(base_path).convert("RGB")
            expected = Image.open(out / "pre-port-with-source.png").convert("RGB")
            assert baseline.size == expected.size == legacy.size == original.size
            assert ImageChops.difference(legacy, baseline).getbbox() is None
            assert ImageChops.difference(expected, baseline).getbbox() is not None
            assert ImageChops.difference(original, expected).getbbox() is None

            report["synthetic_theme_alerts"] = []
            for style, label in enumerate(STYLES):
                a = Appearance(style, 2)
                for _ in range(5):
                    clock.now += 0.1
                    capture(replace(base, c4_appearance=a, c4_received=clock.now, c4_fresh_until=clock.now + 0.25))
                assert r._c4_gate.active == (style in (1, 4, 5, 6, 7, 8, 10))
                capture(replace(base, c4_appearance=a, alert=ALERT))
                assert r._c4_gate.amount == 0
                report["synthetic_theme_alerts"].append(label)
            report["synthetic_mode_cuts"] = []
            for change in (
                {"gear_text": "P"},
                {"gear_text": "R"},
                {"surround_view_active": True},
                {"camera_view_mode": 2},
            ):
                for _ in range(5):
                    clock.now += 0.2
                    s = replace(
                        base, c4_appearance=Appearance(7, 1), c4_received=clock.now, c4_fresh_until=clock.now + 0.25
                    )
                    capture(s)
                assert r._c4_gate.active
                s = replace(s, **change)
                capture(s)
                assert r._c4_gate.amount == 0
                report["synthetic_mode_cuts"].append(change)

            report["flow_visibility"] = {}
            for screen in (0, 2, 5):
                r.screen_mode = screen
                layouts = [(0, 10), (1, 10)]
                if screen in (0, 2):
                    layouts.append((0, 5))
                for swap, fps in layouts:
                    r.set_panel_layout(swap)
                    for flow, label in ((1, "classic"), (2, "sweep")):
                        r._c4_gate.reset()
                        frames = []
                        meta = NaviItemMeta(1, 0, clock.now)
                        guidance = NaviGuidanceInfo(meta, 320, 20, 1, main_text="測試路口")
                        status = NaviStatusInfo(meta, "navigation", True, False, True)
                        s = replace(
                            base,
                            c4_appearance=Appearance(6, flow),
                            detected_vehicles=(DetectedVehicle("fixture", 28.0, 0.0, primary=True),),
                            tpms=TpmsInfo(35, 36, 35, 36),
                            navi_live=NaviLiveState(1, "offline", current=guidance, status=status) if screen == 0 else None,
                        )
                        off = replace(s, c4_appearance=Appearance(6))
                        for _ in range(2):
                            capture(replace(off, alert=ALERT))
                            capture(off)
                        without = image(capture(off))
                        offset = r._driving_panel_offset_design_x()
                        center = 960 - r._world_view_shift_x(s)
                        panel = r._information_panel_x(native.NAVI_LIVE_PANEL_X)
                        if screen == 0:
                            assert r._effective_screen_mode(s) == native.CLUSTER_SCREEN_MODE_NAV_MODEL
                        gauge_offset = 230. if screen == 0 and swap == 0 else 0.
                        ranges = (
                            (0, 0, 370, 480),
                            (center - 100, 0, center + 100, 480),
                            (
                                native.SIDE_GAUGE_LEFT_CENTER_X + gauge_offset - 45,
                                40,
                                native.SIDE_GAUGE_LEFT_CENTER_X + gauge_offset + native.SIDE_GAUGE_COLUMN_GAP + 45,
                                375,
                            ),
                            (native.TPMS_STATUS_CENTER_X + gauge_offset - 60, 351, native.TPMS_STATUS_CENTER_X + gauge_offset + 60, 480),
                        )
                        boxes = [
                            (round(l + offset), round(t * 462 / 480), round(h + offset), round(b * 462 / 480))
                            for l, t, h, b in ranges
                        ]
                        boxes.append((int(panel), 0, int(panel + native.NAVI_LIVE_PANEL_W), 462))
                        active_changes = 0
                        bright_counts = []
                        off_luma = luma(without)
                        for i in range(18):
                            clock.now += 1 / fps
                            s = replace(s, c4_received=clock.now, c4_fresh_until=clock.now + 0.25)
                            frame = image(capture(s))
                            diff = ImageChops.difference(frame, without)
                            if r._c4_gate.amount == 0:
                                assert diff.getbbox() is None, (screen, swap, label, i)
                            else:
                                active_changes += diff.getbbox() is not None
                                if i / fps >= 0.8:
                                    bright_counts.append(int(np.count_nonzero(luma(frame) - off_luma >= 32)))
                                for box in boxes:
                                    assert diff.crop(box).getbbox() is None, (
                                        screen,
                                        swap,
                                        label,
                                        i,
                                        box,
                                        diff.crop(box).getbbox(),
                                    )
                                    report["synthetic_protected_checks"] += 1
                            frames.append(frame)
                        assert active_changes >= 10, (screen, swap, label, active_changes)
                        median = float(np.median(bright_counts))
                        report["flow_visibility"][f"screen{screen}-swap{swap}-{fps}fps-{label}"] = {
                            "n": len(bright_counts), "median_pixels": median, "min_pixels": min(bright_counts),
                        }
                        # At 1920 × 462 the old night effect could pass a nonempty-diff
                        # check with only a few dozen clearly visible pixels.
                        assert median >= 1400 and min(bright_counts) >= 400, (screen, swap, fps, label, bright_counts)
                        if screen == 2 and swap == 0 and fps == 10:
                            frames[-1].save(out / f"synthetic-{label}-on.png")
                            without.save(out / "synthetic-monitor-off.png")
                            frames[0].save(
                                out / f"synthetic-{label}.gif",
                                save_all=True,
                                append_images=frames[1:],
                                duration=100,
                                loop=0,
                                disposal=2,
                            )
                        alert = replace(s, alert=ALERT)
                        with_alert = image(capture(alert))
                        assert r._c4_gate.amount == 0
                        assert (
                            ImageChops.difference(
                                with_alert, image(capture(replace(alert, c4_appearance=Appearance(6))))
                            ).getbbox()
                            is None
                        )
                        if screen == 2 and swap == 0 and fps == 10:
                            with_alert.save(out / "synthetic-alert.png")

            data = json.loads(FIXTURE.read_text())
            r.set_panel_layout(0)
            r.screen_mode = 5
            for clip in data["clips"]:
                starts = 0
                active = False
                r._c4_gate.reset()
                for row in clip["rows"]:
                    clock.now += clip["step"]
                    s = recorded_state(replace(standby_state(), c4_appearance=Appearance(6, 2)), data, row, clock.now)
                    frame = capture(s)
                    if r._c4_gate.active and not active:
                        starts += 1
                        (out / f"recorded-{clip['id']}-start.png").write_bytes(frame)
                    active = r._c4_gate.active
                assert starts == int(clip["id"] == "case-3"), (clip["id"], starts)
                report["recorded_guard_starts"][clip["id"]] = starts

            # Profile the production PNG path, recording buffered file writes separately.
            r.profile_enabled = True
            stages = {
                "render_to_image.draw_to_target": "draw",
                "render_to_image.readback_texture": "readback",
                "render_to_png.export_png": "png_encode",
            }
            scratch = out / ".write-sample.png"
            for i in range(65):
                r.clear_profile_samples()
                clock.now += 0.1
                s = replace(
                    base, c4_appearance=Appearance(7, 2), c4_received=clock.now, c4_fresh_until=clock.now + 0.25
                )
                frame = capture(s)
                t = time.perf_counter()
                scratch.write_bytes(frame)
                write_ms = (time.perf_counter() - t) * 1000
                if i >= 5:
                    timing["file_write"].append(write_ms)
                    for stage, ms in r.profile_samples():
                        if stage in stages:
                            timing[stages[stage]].append(ms)
            scratch.unlink()
    finally:
        r.close()
    report["software_render_ms"] = {
        k: dict(n=len(v), median=float(np.median(v)), p95=float(np.percentile(v, 95)), p99=float(np.percentile(v, 99)))
        for k, v in timing.items()
    }
    assert set(timing) == {"draw", "readback", "png_encode", "file_write"} and all(
        len(v) == 60 for v in timing.values()
    )
    report["fixture_sha256"] = hashlib.sha256(FIXTURE.read_bytes()).hexdigest()
    (out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps(report, ensure_ascii=False))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    run(parser.parse_args().output)
