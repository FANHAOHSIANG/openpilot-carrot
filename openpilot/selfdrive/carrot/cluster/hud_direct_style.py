"""Native direct-display themes. Shared Mac palette and frame data; no Mac I/O.
No control, lane geometry, alert or native speed/sign changes.
"""
from dataclasses import replace
from functools import lru_cache
import time

PALETTES = {
    "ar": ((4, 10, 16), (12, 30, 42), (43, 60, 72), (61, 97, 113)),
    "oem": ((6, 9, 13), (21, 29, 38), (37, 44, 53), (67, 83, 99)),
    "minimal": ((0, 0, 0), (12, 14, 17), (24, 27, 30), (63, 70, 78)),
    "tesla": ((10, 11, 14), (24, 26, 30), (49, 53, 59), (69, 77, 89)),
    "bmw": ((6, 9, 18), (19, 27, 48), (35, 42, 59), (76, 94, 125)),
    "hyundai": ((4, 12, 15), (15, 30, 34), (31, 46, 49), (60, 92, 96)),
}
PALETTES.update({
    "premium": ((7,13,23),(22,34,48),(40,53,66),(103,129,153)),
    "technology": ((2,9,19),(9,27,44),(29,51,68),(50,128,157)),
    "clarity": ((8,11,15),(21,27,35),(42,48,56),(121,137,152)),
    "fusion": ((5,12,24),(17,30,47),(35,51,70),(83,118,158)),
})
FRAMES = {
    "ar": (16., 2.5, (67,213,233), 1.0),
    "oem": (12., 1.5, (154,188,211), 1.0),
    "minimal": (2., 1., (125,145,155), .94),
    "tesla": (22., 1., (110,155,220), 1.02),
    "bmw": (4., 3., (111,169,247), 1.0),
    "hyundai": (18., 2., (92,203,190), .98),
}
FRAMES.update({
    "premium": (24.,2.6,(179,207,225),1.02),
    "technology": (8.,3.2,(78,220,245),1.04),
    "clarity": (6.,2.2,(206,221,235),1.05),
    "fusion": (16.,2.8,(108,178,242),1.03),
})
SCENE_ART = {
    "ar": ((2,12,22),(16,47,60),(38,178,204)),
    "oem": ((8,15,24),(24,33,44),(119,164,194)),
    "minimal": ((0,0,0),(0,0,0),(76,95,107)),
    "tesla": ((12,16,23),(29,37,47),(77,129,196)),
    "bmw": ((4,10,26),(20,37,65),(54,124,235)),
    "hyundai": ((5,15,23),(28,53,65),(95,193,207)),
}
SCENE_ART.update({
    "premium": ((6,12,22),(26,40,56),(164,194,217)),
    "technology": ((2,8,18),(12,40,59),(66,211,241)),
    "clarity": ((8,11,15),(24,33,42),(157,177,196)),
    "fusion": ((5,11,24),(23,43,68),(100,171,238)),
})

THEMES=("original","ar","oem","minimal","tesla","bmw","hyundai","premium","technology","clarity","fusion")
PARAM="ClusterDirectHudStyle"
_next_read=0.
_selected="original"
_params=None

def choice(raw):
    if type(raw) is int:
        i=raw
    elif isinstance(raw,(str,bytes)) and raw in tuple(str(i).encode() if isinstance(raw,bytes) else str(i) for i in range(12)):
        i=int(raw)
    else:
        return "original"
    return THEMES[i-1] if 1<=i<=len(THEMES) else "original"

def selected(now=None):
    global _next_read,_selected,_params
    now=time.monotonic() if now is None else now
    if now<_next_read:
        return _selected
    _next_read=now+1.
    try:
        if _params is None:
            from openpilot.common.params import Params
            _params=Params()
        _selected=choice(_params.get(PARAM))
    except (ImportError,OSError,ValueError,TypeError,KeyError,RuntimeError,AttributeError):
        _selected="original"
    return _selected

def allowed(state,screen_mode,normal_modes):
    return (screen_mode in normal_modes and getattr(state,"camera_view_mode",None)==0
            and not getattr(state,"surround_view_active",True)
            and getattr(state,"alert",None) is None
            and getattr(state,"gear_text",None)=="D"
            and not getattr(state,"longitudinal_plan_fcw",False))

@lru_cache(maxsize=24)
def palette(base,theme):
    if theme not in PALETTES:
        return base
    bg,panel,road,border=PALETTES[theme]
    # Keep semantic native colors, including road edges, path, warnings and labels.
    return replace(base,bg=bg,panel_bg=panel,road=road,faint=border,
                   gauge_bg=panel,route_panel_bg=panel,route_video_bg=bg)

# Each profile has distinct instrument trim, drawn behind native labels.
# Normalized frame points, no implied road or safety semantics.
SHAPES={
    "ar": ((.02,.26,.02,.05),(.02,.05,.25,.05),(.75,.05,.98,.05),(.98,.05,.98,.26),(.02,.95,.25,.95),(.75,.95,.98,.95)),
    "oem": ((.06,.04,.94,.04),(.06,.96,.94,.96)),
    "minimal": ((.18,.96,.82,.96),),
    "tesla": ((.04,.12,.04,.85),(.96,.12,.96,.85),(.12,.96,.88,.96)),
    "bmw": ((.03,.35,.12,.06),(.12,.06,.47,.06),(.53,.94,.88,.94),(.88,.94,.97,.65)),
    "hyundai": ((.04,.18,.15,.05),(.15,.05,.96,.05),(.04,.93,.86,.93),(.86,.93,.96,.80)),
    "premium": ((.08,.04,.92,.04),(.04,.12,.04,.88),(.96,.12,.96,.88),(.08,.96,.92,.96),(.14,.90,.86,.90)),
    "technology": ((.02,.28,.02,.04),(.02,.04,.28,.04),(.72,.04,.98,.04),(.98,.04,.98,.28),(.02,.72,.02,.96),(.02,.96,.28,.96),(.72,.96,.98,.96),(.98,.96,.98,.72)),
    "clarity": ((.04,.05,.96,.05),(.04,.95,.96,.95),(.04,.05,.04,.95),(.96,.05,.96,.95)),
    "fusion": ((.03,.22,.12,.04),(.12,.04,.88,.04),(.88,.04,.97,.22),(.03,.78,.12,.96),(.12,.96,.88,.96),(.88,.96,.97,.78)),
}

def draw_backdrop(rl,theme,width,height):
    if theme not in SCENE_ART:
        return
    top,bottom,_=SCENE_ART[theme]
    rl.draw_rectangle_gradient_v(0,0,width,height,rl.Color(*top,255),rl.Color(*bottom,255))
    # Finish batch before renderer may switch viewport.
    rl.rl_draw_render_batch_active()

def draw_trim(rl,theme,x,y,w,h):
    if theme not in SHAPES:
        return
    _,thick,rgb,_=FRAMES[theme]
    from hud_material import draw_material
    draw_material(rl,theme,"instrument",x,y,w,h,PALETTES[theme][1],rgb)
    for a,b,c,d in SHAPES[theme]:
        rl.draw_line_ex(rl.Vector2(x+w*a,y+h*b),rl.Vector2(x+w*c,y+h*d),thick,rl.Color(*rgb,100))
