"""Display-only checks for split HUD steady-speed streak visibility."""
import math
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'openpilot/selfdrive/carrot/cluster'))
from hud_cruise_flow import cruise_streaks, mask_segments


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
                        self.assertGreater(visibility[0],.12*visibility[1],
                                           (width,height,night,level,amount))

    def test_non_split_and_non_c4_geometry_is_unchanged(self):
        for cx in (.427,.5):
            for i in range(20):
                args=(cx,i/20,.8,(154,188,211),True,1124/1920,'medium')
                old=cruise_streaks(*args)
                c4=cruise_streaks(*args,c4_contrast=True)
                self.assertEqual({line[:5] for line in old},{line[:5] for line in c4})


if __name__ == '__main__':
    unittest.main()
