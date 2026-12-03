"""CPU-only synthetic geometry and fake drawing benchmark, never vehicle I/O."""
import json,time,statistics,sys
from pathlib import Path
from types import SimpleNamespace
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"cluster"))
from hud_direct_style import THEMES,draw_trim
from hud_motion_art import effect_lines

class CountOnly:
    def __init__(self):
        self.calls=0
    def Vector2(self,*args):
        return args
    def Color(self,*args):
        return args
    def draw_line_ex(self,*args):
        self.calls+=1
    def draw_rectangle_gradient_v(self,*args):
        self.calls+=1

def main():
    rows={}
    st=SimpleNamespace(onroad=True,gear_text="D",speed_kph=80.,accel_mps2=1.5,
        camera_view_mode=0,surround_view_active=False,alert=None,
        left_signal=False,right_signal=False,longitudinal_plan_fcw=False)
    for theme in THEMES:
        samples=[]
        count=0
        for j in range(5):
            r=CountOnly()
            started=time.perf_counter()
            for i in range(1000):
                draw_trim(r,theme,18.,180.,315.,224.)
                effect_lines(st,(False,False),i*.05,"medium")
            samples.append((time.perf_counter()-started)*1000./1000)
            count=r.calls//1000
        rows[theme]={"median_cpu_ms":statistics.median(samples),"max_cpu_ms":max(samples),
                     "material_draw_calls":count}
    print(json.dumps({"scope":"Linux CI CPU-only synthetic geometry + no-op graphics calls, not C4 FPS or GPU time","iterations_per_sample":1000,"themes":rows},indent=2))
if __name__=="__main__":
    main()
