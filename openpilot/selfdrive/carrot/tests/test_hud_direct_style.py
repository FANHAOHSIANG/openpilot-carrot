import unittest,sys
from pathlib import Path
from types import SimpleNamespace
from dataclasses import dataclass
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"cluster"))
from hud_direct_style import THEMES,SHAPES,PALETTES,FRAMES,SCENE_ART,choice,allowed,palette

@dataclass(frozen=True)
class Theme:
    bg:tuple=(0,0,0)
    panel_bg:tuple=(0,0,0)
    road:tuple=(0,0,0)
    faint:tuple=(0,0,0)
    gauge_bg:tuple=(0,0,0)
    route_panel_bg:tuple=(0,0,0)
    route_video_bg:tuple=(0,0,0)
    path_body:tuple=(1,2,3,4)

class StyleTests(unittest.TestCase):
    def test_ids_and_palettes(self):
        self.assertEqual(len(THEMES),11)
        self.assertEqual([choice(str(i).encode()) for i in range(1,12)],list(THEMES))
        for v in (None,True,0,-1,12,"03",b"bad"):
            self.assertEqual(choice(v),"original")
        for d in (SHAPES,PALETTES,FRAMES,SCENE_ART):
            self.assertEqual(set(d),set(THEMES[1:]))
        self.assertEqual(len(set(SHAPES.values())),10)
        original=Theme()
        self.assertIs(palette(original,"original"),original)
        for name in THEMES:
            self.assertEqual(palette(original,name).path_body,original.path_body)
    def test_camera_and_alert_guard(self):
        st=SimpleNamespace(camera_view_mode=0,surround_view_active=False,alert=None,gear_text="D")
        self.assertTrue(allowed(st,0,(0,7)))
        for attr,value in (("camera_view_mode",1),("surround_view_active",True),("alert",object()),("gear_text","R"),("longitudinal_plan_fcw",True)):
            d=vars(st)|{attr:value}
            self.assertFalse(allowed(SimpleNamespace(**d),0,(0,7)))
        self.assertFalse(allowed(st,3,(0,7)))

class TestMaterial(unittest.TestCase):
    def test_bounded_primitive_count(self):
        from hud_material import material_ops, PROFILES
        from hud_direct_style import draw_trim
        class FakeRL:
            def __init__(self):
                self.calls=0
            def Vector2(self,*a):
                return a
            def Color(self,*a):
                return a
            def draw_line_ex(self,*a):
                self.calls+=1
            def draw_rectangle_gradient_v(self,*a):
                self.calls+=1
        for theme in THEMES:
            rl=FakeRL()
            draw_trim(rl,theme,18,180,315,224)
            expected=len(material_ops(theme,"instrument"))+len(SHAPES.get(theme,()))
            self.assertEqual(rl.calls,expected)
            self.assertLessEqual(rl.calls,24)
        self.assertEqual(len(PROFILES),10)

if __name__=="__main__":
    unittest.main()
