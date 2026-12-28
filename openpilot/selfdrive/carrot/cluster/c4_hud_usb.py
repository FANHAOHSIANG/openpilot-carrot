"""Use the upstream USB drive renderer with Long Test theme and locale choices."""
from cluster_display import CLUSTER_LANGUAGE_ZH_TW
from c4_hud_style import DEFAULT
from modern_usb import renderer_for as drive_renderer


def renderer_for(base, *, live=False):
    class LongTestRenderer(drive_renderer(base, live=live)):
        def _modern(self, state):
            if state.c4_appearance != DEFAULT or getattr(state.alert, "size", 0):
                return False
            return super()._modern(state)

        def _draw_trip_report_panel_contents(self, state):
            if self.language == CLUSTER_LANGUAGE_ZH_TW:
                return base._draw_trip_report_panel_contents(self, state)
            return super()._draw_trip_report_panel_contents(state)

    return LongTestRenderer
