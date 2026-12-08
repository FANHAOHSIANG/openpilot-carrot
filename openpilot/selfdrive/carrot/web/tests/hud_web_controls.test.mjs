import test from "node:test";
import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import {resolveSettingChoiceLayout} from "../src/features/settings/choice_dialog.js";

const catalog=JSON.parse(readFileSync(new URL("../../../carrot_settings.json",import.meta.url),"utf8"));
const byName=Object.fromEntries(catalog.params.map(p=>[p.name,p]));
const group=catalog.menu.find(c=>c.id==="DISPLAY").groups.find(g=>g.id==="DISP_HUD");
test("independent HUD controls have distinct menu sections and localized choices",()=>{
  const direct=group.groups.find(s=>s.id==="HUD_C4_DIRECT");
  const mac=group.groups.find(s=>s.id==="HUD_MAC");
  assert.equal(direct.zh,"C4 直連 HUD");
  assert.equal(mac.zh,"Mac 外接 HUD");
  assert.deepEqual(direct.params,["ClusterHud","ClusterHudLanguage","ClusterHudIndicatorInfo", "ClusterC4HudStyle", "ClusterC4HudCruiseFlow", "ClusterC4HudWarpStyle", "ClusterC4HudWarpOnAccel", "ClusterC4HudWarpOffAccel", "ClusterC4HudWarpDwellMs"]);
  assert.equal(new Set([...direct.params,...mac.params]).size,direct.params.length+mac.params.length);
  for(const name of ["ClusterMacHudEnabled","ClusterMacHudLanguage","ClusterMacHudStyle",
    "ClusterMacHudWarp","ClusterHudMotionLevel","ClusterHudMotionAccel"]){
    assert.ok(mac.params.includes(name),name);
    const p=byName[name];
    assert.equal(resolveSettingChoiceLayout(p),"list");
    for(const lang of ["zh","en","ko"])assert.equal(p.options[lang].length,p.max+1);
  }
  assert.equal(byName.ClusterMacHudEnabled.default,1);
  assert.equal(byName.ClusterHud.default,0);
  assert.deepEqual(byName.ClusterMacHudStyle.options.en.slice(1,8),["Original","AR","OEM","Minimal","Tesla","BMW","Hyundai"]);
  assert.deepEqual(byName.ClusterMacHudStyle.options.en.slice(8),["Premium","Technology","Clarity","Fusion"]);
});

test("warp tuning extends Mac section without changing existing IDs or enabling by default",()=>{
  const mac=group.groups.find(s=>s.id==="HUD_MAC");
  const names=["ClusterMacHudWarpStyle","ClusterMacHudWarpThresholdSource","ClusterMacHudWarpOnAccel","ClusterMacHudWarpOffAccel","ClusterMacHudWarpDwellMs"];
  for(const name of names)assert.equal(mac.params.filter(x=>x===name).length,1);
  assert.deepEqual(byName.ClusterMacHudWarpStyle.options.zh,["沿用 Mac 本機","經典光條（舊版）","連續後掠（新版）"]);
  assert.equal(byName.ClusterMacHudWarpStyle.default,0);
  assert.equal(byName.ClusterMacHudWarpThresholdSource.default,0);
  const on=byName.ClusterMacHudWarpOnAccel,off=byName.ClusterMacHudWarpOffAccel;
  for(const p of [on,off]){
    assert.equal(resolveSettingChoiceLayout(p),"list");
    for(const lang of ["zh","en","ko"])assert.equal(p.options[lang].length,p.max-p.min+1);
  }
  assert.equal(on.options.zh[on.default-on.min],"1.8 m/s²");
  assert.equal(off.options.zh[off.default-off.min],"1.2 m/s²");
  assert.equal(byName.ClusterMacHudWarpDwellMs.default,350);
  assert.equal(byName.ClusterMacHudWarpDwellMs.display_unit,"timeMs");
  assert.equal(byName.ClusterMacHudWarp.default,0);
});
