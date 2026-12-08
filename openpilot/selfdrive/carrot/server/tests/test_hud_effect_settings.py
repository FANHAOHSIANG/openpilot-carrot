"""Web writes, schema and read-only display snapshot contracts; no vehicle I/O."""
import asyncio
import json
from pathlib import Path
from unittest.mock import patch
import pytest
from openpilot.selfdrive.carrot.server.services import params as service
from openpilot.selfdrive.carrot.server.services.hud_effect_settings import HUD_WARP_LIMITS, validate_hud_effect_update

ROOT = Path(__file__).resolve().parents[5]
CATALOG = json.loads((ROOT/'openpilot/selfdrive/carrot_settings.json').read_text())
BY_NAME = {p['name']: p for p in CATALOG['params']}


def read_defaults(names, defaults):
  return defaults.copy()


def test_catalog_integrates_existing_mac_section_and_labels():
  groups = next(g for c in CATALOG['menu'] if c['id']=='DISPLAY' for g in c['groups'] if g['id']=='DISP_HUD')['groups']
  mac = next(g for g in groups if g['id']=='HUD_MAC')
  direct = next(g for g in groups if g['id']=='HUD_C4_DIRECT')
  assert set(HUD_WARP_LIMITS) <= set(mac['params'])
  assert not set(HUD_WARP_LIMITS) & set(direct['params'])
  assert len(mac['params']) == len(set(mac['params']))
  for key,(lo,hi,default) in HUD_WARP_LIMITS.items():
    meta=BY_NAME[key]
    assert (meta['min'],meta['max'],meta['default']) == (lo,hi,default)
    if 'options' in meta:
      assert all(len(meta['options'][lang])==hi-lo+1 for lang in ('ko','en','zh'))
    assert f'{{"{key}", {{PERSISTENT, INT, "{default}"}}}}' in (ROOT/'openpilot/common/params_keys.h').read_text()
  on=BY_NAME['ClusterMacHudWarpOnAccel']
  assert on['options']['zh'][18-on['min']] == '1.8 m/s²'


@pytest.mark.parametrize('name',list(HUD_WARP_LIMITS))
@pytest.mark.parametrize('value',[None,True,[],{},'NaN',float('inf'),1.1,-1,100000])
def test_malformed_values_not_clamped(name,value):
  with pytest.raises(ValueError):validate_hud_effect_update(name,value,read_defaults)


def test_pair_validation_and_local_escape():
  with pytest.raises(ValueError):validate_hud_effect_update('ClusterMacHudWarpOnAccel',12,read_defaults)
  with pytest.raises(ValueError):validate_hud_effect_update('ClusterMacHudWarpOffAccel',18,read_defaults)
  validate_hud_effect_update('ClusterMacHudWarpOffAccel',11,read_defaults)
  validate_hud_effect_update('ClusterMacHudWarpOnAccel',28,read_defaults)
  bad=lambda names,defaults:{**defaults,'ClusterMacHudWarpOnAccel':5,'ClusterMacHudWarpOffAccel':12}
  validate_hud_effect_update('ClusterMacHudWarpThresholdSource',0,bad)
  with pytest.raises(ValueError):validate_hud_effect_update('ClusterMacHudWarpThresholdSource',1,bad)


def test_failed_write_preserves_settings(monkeypatch):
  monkeypatch.setattr(service,'HAS_PARAMS',False)
  monkeypatch.setattr(service,'_mem_store',{})
  service.set_param_value('ClusterMacHudWarpOnAccel',28,BY_NAME['ClusterMacHudWarpOnAccel'])
  before=service._mem_store.copy()
  with pytest.raises(ValueError):service.set_param_value('ClusterMacHudWarpOffAccel',30,BY_NAME['ClusterMacHudWarpOffAccel'])
  assert service._mem_store==before
  service.set_param_value('ClusterMacHudWarpOffAccel',18,BY_NAME['ClusterMacHudWarpOffAccel'])
  service.set_param_value('ClusterMacHudWarpThresholdSource',1,BY_NAME['ClusterMacHudWarpThresholdSource'])
  assert service._mem_store['ClusterMacHudWarpThresholdSource']=='1'


@pytest.mark.parametrize("name", ["ClusterMacHudWarpOnAccel", "ClusterC4HudWarpOnAccel", "ClusterC4HudWarpStyle"])
def test_api_returns_validation_error_without_write(monkeypatch,name):
  # Load the actual API without booting unrelated camera/IPC feature packages.
  import importlib.util
  import sys
  from types import ModuleType
  prefix='openpilot.selfdrive.carrot.server.features'
  package=ModuleType(prefix)
  package.__path__=[str(ROOT/'openpilot/selfdrive/carrot/server/features')]
  system=ModuleType(prefix+'.system')
  system.is_drive_engaged=lambda request:False
  monkeypatch.setitem(sys.modules,prefix,package)
  monkeypatch.setitem(sys.modules,prefix+'.system',system)
  spec=importlib.util.spec_from_file_location(prefix+'.params',ROOT/'openpilot/selfdrive/carrot/server/features/params.py')
  api=importlib.util.module_from_spec(spec)
  spec.loader.exec_module(api)
  class Request:
    async def json(self):return {'name':name,'value':'NaN'}
  monkeypatch.setattr(api,'get_settings_cached',lambda:(CATALOG,{},BY_NAME,[]))
  with patch.object(api,'set_param_value') as write:
    response=asyncio.run(api.api_param_set(Request()))
  assert response.status==400
  assert json.loads(response.text)['ok'] is False
  write.assert_not_called()


def test_unrelated_keys_do_not_read_thresholds():
  def fail(*a):raise AssertionError('unrelated setting touched')
  validate_hud_effect_update('ClusterHud',1,fail)
  validate_hud_effect_update('CustomSteerRatio',14,fail)
