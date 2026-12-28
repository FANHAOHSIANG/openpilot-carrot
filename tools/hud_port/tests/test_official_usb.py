"""Render the direct USB driving screen offline with the Long Test overlays."""
import os
from dataclasses import replace
from pathlib import Path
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
from modern_usb import renderer_for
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
                assert r.render_to_png_bytes(replace(state, c4_appearance=Appearance(6))).startswith(b"\x89PNG")
                assert r.render_to_png_bytes(replace(state, alert=ClusterAlert("注意", "", size=2))).startswith(b"\x89PNG")
        finally:
            r.close()


if __name__ == "__main__":
    render_offline()
