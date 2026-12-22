"""Display-only checks for split HUD steady-speed streak visibility."""
import ast
import math
from types import SimpleNamespace as State
from unittest.mock import patch
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'openpilot/selfdrive/carrot/cluster'))
from hud_cruise_flow import cruise_streaks, mask_segments, split_left_streaks
from c4_hud_flow import MAX_DRAW_CALLS, monitor_safe_segments, streaks, streaks_classic
from c4_hud_style import STYLES
from cluster_config import DESIGN_WIDTH, DESIGN_HEIGHT, current_cluster_theme
import c4_hud_art as art
import hud_ar_finish


def _boxes(cx, width, height):
    center = cx * 1920
    sx, sy = width / 1920, height / 480
    return tuple((l*sx, t*sy, r*sx, b*sy) for l,t,r,b in (
        (0,0,1920,120), (0,0,370,480), (0,252,460,480),
        (center-110,0,center+110,480), (914,0,1100,386),
        (997,350,1127,480), (1124,0,1920,480)))


class SplitCruiseVisibilityTests(unittest.TestCase):
    def test_split_c4_flow_has_visible_left_core_without_overlapping_hud(self):
        # Aggregate over a whole cycle; a single frame may have a naturally fading trail.
        cx = 1124 / 1920 / 2
        for width,height in ((1920,462), (1280,480), (1920,720)):
            regions = _boxes(cx,width,height)
            for night in (False, True):
                for level in ('low','medium'):
                    for amount in (.2,.4,.7,1.):
                        visibility = [0.,0.]
                        for phase in range(100):
                            raw = cruise_streaks(cx,phase/100,amount,(154,188,211),
                                                 night,1124/1920,level,c4_contrast=True)
                            lines = mask_segments(raw,regions,width,height)
                            self.assertLessEqual(len(lines),160)
                            for x,y,xx,yy,thickness,rgb,opacity in lines:
                                visibility[x>=cx] += math.hypot((x-xx)*width,(y-yy)*height)*thickness*opacity
                                pad=thickness*height/480/2
                                for t in (0.,.25,.5,.75,1.):
                                    px=(x+(xx-x)*t)*width
                                    py=(y+(yy-y)*t)*height
                                    self.assertFalse(any(l-pad+1e-6<px<r+pad-1e-6 and
                                                        top-pad+1e-6<py<bottom+pad-1e-6
                                                        for l,top,r,bottom in regions))
                        self.assertGreater(visibility[1],0)
                        self.assertGreater(visibility[0],.25*visibility[1],
                                           (width,height,night,level,amount))

    def test_non_split_and_non_c4_geometry_is_unchanged(self):
        for cx in (.427,.5):
            for i in range(20):
                args=(cx,i/20,.8,(154,188,211),True,1124/1920,'medium')
                old=cruise_streaks(*args)
                c4=cruise_streaks(*args,c4_contrast=True)
                self.assertEqual({line[:5] for line in old},{line[:5] for line in c4})

    def test_renderer_supplements_decorative_path_without_changing_right(self):
        src=Path(__file__).resolve().parents[3]/'openpilot/selfdrive/carrot/cluster/cluster_renderer.py'
        tree=ast.parse(src.read_text())
        method=next(m for c in tree.body if isinstance(c,ast.ClassDef)
                    for m in c.body if isinstance(m,ast.FunctionDef) and m.name=='_draw_c4_flow')
        width,height=1920,462
        cx=1124/1920/2
        env=dict(globals(),rl=object(),NAVI_LIVE_PANEL_X=1124,SIDE_GAUGE_LEFT_CENTER_X=968,
                 SIDE_GAUGE_COLUMN_GAP=78,TPMS_STATUS_CENTER_X=1062)
        exec(compile(ast.Module(body=[method],type_ignores=[]),str(src),'exec'),env)
        night=current_cluster_theme(1).is_dark
        for style,choice in enumerate(STYLES):
            if choice not in ('ar','technology','premium','bmw','hyundai','tesla','fusion'):
                continue
            for flow,geom in ((1,streaks_classic),(2,streaks)):
                for phase in (0.13,.37,.61,.85):
                    gate=State(phase=phase,amount=.75)
                    renderer=State(width=width,height=height,theme_mode=1,_c4_style=style,
                        _world_view_shift_x=lambda _:width*(.5-cx),
                        _driving_panel_offset_design_x=lambda:0,
                        _c4_compact_navigation=lambda _:False,
                        _c4_gate=gate,_c4_cruise=State(phase=phase,amount=.7))
                    state=State(c4_appearance=State(flow=flow,cruise=1))
                    old=monitor_safe_segments(geom(cx,phase,.75,choice,night,1124/1920),_boxes(cx,width,height),width,height)
                    if not old:
                        continue
                    hits=[]
                    with patch.object(hud_ar_finish,'draw_flow_stroke',side_effect=lambda _,*a,**k:hits.append(a)):
                        env['_draw_c4_flow'](renderer,state)
                    self.assertGreater(len(hits),len(old),(choice,flow,phase))
                    # Existing strokes, including protected right flank, unchanged.
                    for hit,(x,y,xx,yy,w,rgb,alpha) in zip(hits,old):
                        self.assertEqual(hit,(x*width,y*height,xx*width,yy*height,w*(height/480),rgb,alpha))
                    self.assertTrue(all(hit[0]<cx*width and hit[2]<cx*width for hit in hits[len(old):]))

    def test_supplement_requires_split_layout_and_nonzero_active_amount(self):
        for cx,amount in ((.29375,0.),(.5,.8),(.427,.8)):
            self.assertEqual(split_left_streaks(cx,.5,amount,(154,188,211),True),())


if __name__ == '__main__':
    unittest.main()
