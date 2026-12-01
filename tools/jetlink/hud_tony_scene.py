"""Optional bounded export of Tony display-only observations; no model or control access."""
import json
import math
import time
from pathlib import Path

ROOT = Path('/dev/shm')
FLAG = Path('/data/tony_scene_hud_enabled')
KINDS = frozenset(('car','truck','bus','van','motorcycle','bicycle','person'))

def number(x):
    try:
        return type(x) in (float,int) and math.isfinite(x)
    except OverflowError:
        return False

def read(path, limit):
    try:
        with path.open('rb') as f:
            raw = f.read(limit+1)
        if len(raw) <= limit:
            val = json.loads(raw)
            if isinstance(val,dict):
                return val
    except (OSError, ValueError, TypeError):
        pass
    return {}

def boot_now():
    return time.clock_gettime(time.CLOCK_BOOTTIME) if hasattr(time,'CLOCK_BOOTTIME') else time.monotonic()

def age(packet, now, boot, stamp, limit):
    t = packet.get(stamp)
    if not number(t):
        return None
    a = now - (t*1e-9 if stamp == 'eof' else t)
    if not 0 <= a < limit:
        return None
    if 'bootEof' in packet:
        b = packet['bootEof']
        if not number(b) or not 0 <= boot-b*1e-9 < limit:
            return None
        a = max(a,boot-b*1e-9)
    return round(a,4)

def scene_data(objects, occupancy, now, boot):
    out = {'version':1}
    a = age(objects, now, boot, 'eof', .65)
    if a is not None:
        rows=[]
        for row in (objects.get('objects') if isinstance(objects.get('objects'),list) else [])[:24]:
            if not isinstance(row,list) or len(row) not in (3,4):
                continue
            kind,d,y,*rest=row
            h=rest[0] if rest else None
            if isinstance(kind,str) and kind in KINDS and number(d) and number(y) and 1<=d<=65 and abs(y)<=18 and (h is None or number(h) and abs(h)<=math.pi*2):
                rows.append([kind,d,y,h])
        out.update(objects=rows,objects_age=a)
        for field in ('sources','detectorBackends'):
            src=objects.get(field)
            if isinstance(src,dict):
                out[field]={k:v for k,v in src.items() if k in ('road','wide') and (field=='sources' and isinstance(v,list) and len(v)==2 and all(number(n) for n in v) or field=='detectorBackends' and v in ('cpu','chestnut'))}
        raw=objects.get('unplaced')
        if isinstance(raw,dict):
            out['unplaced']={k:v for k,v in raw.items() if k in KINDS and type(v) is int and 0<v<=24}
        arms=[]
        for line in (objects.get('junction') if isinstance(objects.get('junction'),list) else [])[:8]:
            if isinstance(line,list) and 2<=len(line)<=16 and all(isinstance(pt,list) and len(pt)==2 and all(number(n) for n in pt) and abs(pt[0])<75 and abs(pt[1])<110 for pt in line):
                arms.append(line)
        out['junction']=arms
    a=age(occupancy,now,boot,'stamp',.9)
    if a is not None and 'bootEof' in occupancy:
        rows=[]
        for cell in (occupancy.get('cells') if isinstance(occupancy.get('cells'),list) else [])[:96]:
            if isinstance(cell,list) and len(cell)==3 and all(number(n) for n in cell) and 2<=cell[0]<=45.5 and abs(cell[1])<=17.5 and 1<=cell[2]<=6:
                rows.append(cell)
        out.update(cells=rows,cells_age=a)
    return out if len(out)>1 else None

def optional_scene(now):
    if not FLAG.is_file():
        return None
    return scene_data(read(ROOT/'driving-scene-objects.json',32768),
                      read(ROOT/'driving-scene-occupancy.json',12288), now, boot_now())
