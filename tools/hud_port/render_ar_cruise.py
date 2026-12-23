"""Actual C4 native AR renderer: steady speed, strong handoff, and immediate cuts."""
import os
from dataclasses import replace
from pathlib import Path
import sys
from unittest.mock import patch
from PIL import ImageChops
import numpy as np

from render_evidence import Clock, image, luma, native, SystemStats, signal_mode, PROBE
from c4_hud_style import Appearance, STYLES
from cluster_simulator import ClusterSimulator
from cluster_models import SimulatorInput, ModelPathPoint, LaneMarking, DetectedVehicle
from cluster_models import NaviItemMeta, NaviLiveState, NaviGuidanceInfo, NaviRouteInfo, NaviStatusInfo, ClusterAlert

out=Path(sys.argv[1])
out.mkdir(parents=True,exist_ok=True)
os.environ["EV6_WEATHER_NO_FETCH"]="1"
clock=Clock()
r=native.ClusterUiRenderer(width=1920,height=462,theme_mode="dark",screen_mode=0,language="zh-TW")
r.show_indicator_info=False
def line(offset):
    return tuple(ModelPathPoint(float(d),offset) for d in range(0,81,4))
base=replace(ClusterSimulator().update(SimulatorInput(),.05),onroad=True,gear_text="D",
             ego_brake_lights=False,road_edge_filter_active=True,accel_mps2=0.,
             car_fingerprint="HYUNDAI_IONIQ_5",cruise_kph=80,speed_limit_kph=80,speed_limit_source="v",
             left_road_edge_points=line(-5.4),right_road_edge_points=line(5.4),
             left_road_edge_confidence=.95,right_road_edge_confidence=.95,model_path=line(0.),
             lanes=tuple(LaneMarking(i,color=(225,230,235),style="dashed",model_points=line(i*3.6)) for i in (-1.5,-.5,.5,1.5)),
             detected_vehicles=(DetectedVehicle("L1",24.,0.,source="radarState",primary=True,absolute_speed_kph=68.),))
r.open(hidden=True)
report={}
try:
    font=r._font_for_text(PROBE)
    assert set(map(ord,PROBE))<={font.glyphs[i].value for i in range(font.glyphCount) if font.recs[i].width>0}
    with patch.object(native,"time",clock),patch.object(r._system_stats,"sample",return_value=SystemStats()),patch.object(signal_mode,"_next_read",float("inf")):
        for panel in ("monitor","navigation"):
            for speed in (0.,30.,60.,100.):
                frames=[]
                for i in range(15):
                    clock.now+=.1
                    meta=NaviItemMeta(1,0,clock.now)
                    nav=NaviLiveState(1,"synthetic-ar",current=NaviGuidanceInfo(meta,800,45,13,"縣道120","右轉"),
                                      status=NaviStatusInfo(meta,"navigation",True,False,True),
                                      route=NaviRouteInfo(meta,12300,900,2000,120,14300)) if panel=="navigation" else None
                    s=replace(base,c4_appearance=Appearance(1,2,cruise=2),c4_received=clock.now,
                              c4_fresh_until=clock.now+.25,speed_kph=speed,display_speed_kph=speed,navi_live=nav)
                    frame=image(r.render_to_png_bytes(s))
                    assert r._c4_gate.amount==0.
                    assert bool(r._c4_cruise.amount)==bool(speed)
                    frames.append(frame)
                frames[-1].save(out/f"ar-{panel}-{int(speed)}.png")
                if speed:
                    assert ImageChops.difference(frames[-1],frames[-2]).getbbox()
                    frames[0].save(out/f"ar-{panel}-{int(speed)}.gif",save_all=True,append_images=frames[1:],duration=100,loop=0)
                    with patch.object(r,"_draw_c4_flow",lambda *_:None):
                        off=image(r.render_to_png_bytes(s))
                    on=image(r.render_to_png_bytes(s))
                    if speed==60.:
                        off.save(out/f"ar-{panel}-60-off.png")
                    diff=np.abs(luma(on)-luma(off))
                    count=int(np.count_nonzero(diff>12))
                    assert count>100,(panel,speed,count)
                    for box in ((0,0,370,462),(0,0,1920,115),(1375,0,1920,462)):
                        assert ImageChops.difference(on.crop(box),off.crop(box)).getbbox() is None,(panel,speed,box)
                    report[f"{panel}-{int(speed)}"]=count
                bad=replace(s,alert=ClusterAlert("離線警示","請注意前方",size=2))
                r.render_to_png_bytes(bad)
                assert r._c4_cruise.amount==r._c4_gate.amount==0.
        # Exact-pixel comparison at the same theme, clock, and telemetry. Only
        # the decorative stroke call is disabled for the comparison image.
        for style_id, theme_name in enumerate(STYLES):
            clock.now += .1
            sample = replace(base, c4_appearance=Appearance(style_id, cruise=2),
                             c4_received=clock.now, c4_fresh_until=clock.now+.25,
                             speed_kph=60., display_speed_kph=60.)
            on = image(r.render_to_png_bytes(sample))
            assert r._c4_cruise.amount > 0 and r._c4_gate.amount == 0, theme_name
            with patch.object(r, "_draw_c4_flow", lambda *_: None):
                off = image(r.render_to_png_bytes(sample))
            count = int(np.count_nonzero(np.abs(luma(on)-luma(off)) > 12))
            assert count > 100, (theme_name, count)
            report[f"all-themes-{theme_name}-60"] = count
            if theme_name == "original":
                on.save(out/"original-60-cruise-on.png")
                off.save(out/"original-60-cruise-off.png")

        for i in range(15):
            clock.now+=.1
            r.render_to_png_bytes(replace(s,accel_mps2=2.4,c4_received=clock.now,c4_fresh_until=clock.now+.25))
        assert r._c4_gate.amount>0.
        clock.now+=.1
        r.render_to_png_bytes(replace(s,left_signal=True,c4_received=clock.now,c4_fresh_until=clock.now+.25))
        assert r._c4_gate.amount==r._c4_cruise.amount==0.
finally:
    r.close()
import json
(out/"ar-cruise-native-report.json").write_text(json.dumps({"synthetic":True,"luma_changed_pixels":report},indent=2))
