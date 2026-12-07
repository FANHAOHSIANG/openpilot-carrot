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
  assert.deepEqual(direct.params,["ClusterHud","ClusterHudLanguage","ClusterHudIndicatorInfo"]);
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
