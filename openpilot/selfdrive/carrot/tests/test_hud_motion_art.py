"""Offline display-only tests, runnable without vehicle or raylib."""
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"cluster"))
from hud_motion_art import effect_lines, options_from_values, MOTION_KEYS, AMBER

class TestMotionArt(unittest.TestCase):
    def test_params(self):
        self.assertEqual(options_from_values({})["level"],"off")
        self.assertEqual(options_from_values({MOTION_KEYS[0]:b"3",MOTION_KEYS[1]:1}),dict(level="medium",motion=False,turn=True,hazard=True,night=True))
        for bad in (True,b"4",b"03","-1",None):
            self.assertEqual(options_from_values({MOTION_KEYS[0]:bad})["level"],"off")
    def test_turn_and_alert(self):
        state=SimpleNamespace(onroad=True,gear_text="D",camera_view_mode=0,surround_view_active=False,alert=None,speed_kph=80.,accel_mps2=1.,left_signal=True,right_signal=False)
        lit=effect_lines(state,(True,False),1.,"medium")
        self.assertTrue(lit)
        self.assertTrue(all(color==AMBER and max(x,xx)<.03 for x,y,xx,yy,w,color,a in lit))
        self.assertLess(lit[0][2],lit[0][0])
        self.assertEqual(effect_lines(state,(False,False),1.,"medium"),())
        state.alert=object()
        self.assertEqual(effect_lines(state,(True,False),1.,"medium"),())
if __name__=="__main__":
    unittest.main()
