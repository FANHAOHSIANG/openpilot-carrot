"""PC-only import shims. No param storage, IPC or vehicle hardware."""
import sys,types,logging
def stub(name,**attrs):
 m=types.ModuleType(name);vars(m).update(attrs);sys.modules[name]=m
class NoDevice:
 def __init__(self,*a,**kw):pass
 def get_bool(self,k):return False
 values={}
 def put_int(self,k,v):self.values[k]=v
 def get_int(self,k):return self.values.get(k,0)
 def get_float(self,k):return 0.
 def get(self,k,*a,**kw):return None
stub("openpilot.common.params_pyx", Params=NoDevice, ParamKeyFlag=int, ParamKeyType=int, UnknownKeyName=KeyError)
stub("openpilot.common.swaglog",cloudlog=logging.getLogger("desktop"))
stub("openpilot.system.hardware",PC=True,TICI=False)
stub("setproctitle",getproctitle=lambda:"pytest")
def new_message(service,**kw):
 from openpilot.cereal import log
 m=log.Event.new_message(**kw)
 m.init(service)
 return m
stub("openpilot.cereal.messaging",new_message=new_message)
if __name__=="__main__":
 import pytest
 sys.exit(pytest.main(sys.argv[1:]))
