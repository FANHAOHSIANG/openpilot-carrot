"""Export a synthetic snapshot via the actual producer; no sockets or vehicle data."""
import base64
import json
from pathlib import Path
import sys
from types import SimpleNamespace as NS
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT),str(ROOT/'tools/jetlink')]
import hud_protocol as protocol
import hud_signal
from openpilot.common import indicator_display,jetlink_status
from openpilot.selfdrive.carrot.server.services import params as service


def produce():
  saved={'ClusterMacHudWarp':2,'ClusterMacHudWarpStyle':2,
         'ClusterMacHudWarpThresholdSource':1,'ClusterMacHudWarpOnAccel':18,
         'ClusterMacHudWarpOffAccel':12,'ClusterMacHudWarpDwellMs':350,
         'ClusterMacHudEnabled':1,'ClusterMacHudStyle':9,'ClusterHudMotionLevel':3,
         'ClusterHudMotionAccel':2,'ClusterMacHudPanel':2}
  catalog=json.loads((ROOT/'openpilot/selfdrive/carrot_settings.json').read_text())
  by_name={p['name']:p for p in catalog['params']}
  # Exercise the same validated setter called by Web, using memory storage only.
  with patch.object(service,'HAS_PARAMS',False),patch.object(service,'_mem_store',{}):
    for k,v in saved.items():service.set_param_value(k,v,by_name[k])
    stored=service._mem_store.copy()
  p=object.__new__(protocol.SnapshotBuilder)
  p.sm=NS(update=lambda _:None,updated={},recv_time={},logMonoTime={},valid={'carState':False},alive={'carState':False})
  flags={'IsOffroad':True,'IsOnroad':False}
  p.params=NS(get=lambda key:stored[key].encode() if key in stored else None,get_bool=flags.__getitem__)
  p.mac_display=True
  p.jetson_display=False
  scenes=[]
  p.mac_scene=NS(update=lambda record,active,now:scenes.append(active))
  p.cached={};p.settings={};p.next_send=0.;p.next_params=0.
  p.host_release=None;p.nav_map=None;p.network=NS(address=lambda:'')
  p.camera_previews=lambda:{}
  with patch.object(protocol,'SERVICES',()),patch.object(protocol.time,'monotonic',lambda:10.),\
       patch.object(jetlink_status,'badge',lambda:None),patch.object(hud_signal,'signal_packet',lambda _:{}),\
       patch.object(indicator_display,'current',lambda:{}):
    packet=p.packet()
  record=json.loads(packet)
  assert record['events']=={} and record['cameras']=={}
  assert record['mac_settings_parked'] is True and scenes==[False]
  for k,v in saved.items():assert base64.b64decode(record['params'][k]).decode()==str(v),k
  assert p.next_params==11.,'parameter polling frequency changed'
  assert p.next_send==10.1,'snapshot cadence changed'
  assert protocol.HUD_MESSAGE==0x4000 and protocol.HUD_CAPABILITY=='carrot_hud_v1'
  print('WEB_SETTER_TO_ACTUAL_SNAPSHOT_PASS',len(saved),'keys',len(packet),'bytes')
  return record

if __name__=='__main__':
  result=produce()
  if len(sys.argv)>1:Path(sys.argv[1]).write_text(json.dumps(result,indent=2))
