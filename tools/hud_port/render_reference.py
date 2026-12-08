"""Run with PYTHONPATH pointing to the unmodified C4 checkout and its cluster directory."""

from dataclasses import replace
from pathlib import Path
import sys
from unittest.mock import patch

from cluster_system_monitor import SystemStats
from cluster_live import standby_state
from cluster_renderer import ClusterUiRenderer
from openpilot.selfdrive.carrot import signal_mode

out = Path(sys.argv[1])
out.parent.mkdir(parents=True, exist_ok=True)
s = replace(standby_state(), onroad=True, gear_text="D", speed_kph=68.0, display_speed_kph=68.0, accel_mps2=2.2)
r = ClusterUiRenderer(width=1920, height=462, theme_mode="dark", screen_mode=5, language="zh-TW")
r.show_indicator_info = False
with patch.object(signal_mode, "_next_read", float("inf")):
    r.open(hidden=True)
    try:
        stats = SystemStats()  # Offline fixtures have no device health sample.
        with patch.object(r._system_stats, "sample", return_value=stats):
            for _ in range(3):
                r.render_to_png_bytes(s)
            r.render_to_file(s, out)
    finally:
        r.close()
