"""Read-only actual Web assets with synthetic default settings. Never bind remotely."""
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit
import json,sys
ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT))
from openpilot.selfdrive.carrot.server.services.settings import group_index,build_menu_categories
WEB=ROOT/'openpilot/selfdrive/carrot/web'
s=json.loads((ROOT/'openpilot/selfdrive/carrot_settings.json').read_text())
groups,by,names=group_index(s)
snapshot={'ok':True,'settings':{'apilot':s['apilot'],'groups':names,'categories':build_menu_categories(s,by),
 'items_by_group':groups,'unit_cycle':[1,2,5,10],'has_params':False,'has_param_type':False},
 'values':{k:p.get('default',0) for k,p in by.items()},'device_values':{},'device_groups':[],
 'device_network':{},'device_ssh':{},'favorites':[],'profiles':[],'popular':{},'unit_index':{}}
class Preview(SimpleHTTPRequestHandler):
  def __init__(self,*args,**kw):super().__init__(*args,directory=str(WEB),**kw)
  def do_GET(self):
    path=urlsplit(self.path).path
    if path in ('/','/index.html'):
      text=(WEB/'index.html').read_text();manifest=(WEB/'generated/asset-manifest.json').read_text()
      text=text.replace('id="carrotAssetManifest" type="application/json"></script>',
                        'id="carrotAssetManifest" type="application/json">'+manifest+'</script>',1)
      self.send_response(200);self.send_header('Content-Type','text/html; charset=utf-8');self.end_headers();self.wfile.write(text.encode())
    elif path.startswith('/api/'):
      result={'ok':True,'settings':{},'values':{},'groups':[],'items':[],'devices':[],'logs':[],'files':[]}
      if path=='/api/settings/snapshot':result=snapshot
      elif path=='/api/settings':result=dict(snapshot['settings'],ok=True)
      self.send_response(200);self.send_header('Content-Type','application/json');self.end_headers();self.wfile.write(json.dumps(result).encode())
    else:super().do_GET()
  def do_POST(self):self.send_error(405)
  def do_PUT(self):self.send_error(405)
  def do_DELETE(self):self.send_error(405)
  def do_PATCH(self):self.send_error(405)
if __name__=='__main__':ThreadingHTTPServer(('127.0.0.1',18953),Preview).serve_forever()
