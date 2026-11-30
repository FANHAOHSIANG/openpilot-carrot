import test from "node:test";
import assert from "node:assert/strict";
import "../js/lane-hud-observe.js";
const {KEY,readMode,setEnabled,bindQuickSetting}=globalThis.CarrotLaneHudObserve;
const make=()=>{let value=null;return {getItem:k=>{assert.equal(k,KEY);return value;},setItem:(k,v)=>{assert.equal(k,KEY);value=v;}}};
test("off by default, switch on always, off again",()=>{const s=make();assert.equal(readMode(s),"off");assert.equal(setEnabled(s,true),true);assert.equal(readMode(s),"always");assert.equal(setEnabled(s,false),true);assert.equal(readMode(s),"off");});
test("legacy auto retained and malformed fails closed",()=>{const s=make();s.setItem(KEY,"auto");assert.equal(readMode(s),"auto");s.setItem(KEY,"bogus");assert.equal(readMode(s),"off");assert.equal(setEnabled(s,1),false);});
test("unavailable storage",()=>{assert.equal(readMode({getItem(){throw Error()}}),"off");assert.equal(setEnabled({setItem(){throw Error()}},true),false);assert.equal(setEnabled({setItem(){},getItem(){return "off"}},true),false);});
test("quick setting binds shared storage and cross-tab events",()=>{const ev={},we={},de={},s=make(),input={checked:true,addEventListener:(k,f)=>ev[k]=f},status={textContent:""};let calls=0;const doc={getElementById:k=>k==="laneObserveEnabled"?input:status,addEventListener:(k,f)=>de[k]=f};const win={localStorage:s,addEventListener:(k,f)=>we[k]=f};bindQuickSetting(doc,win,()=>calls++);assert.equal(input.checked,false);input.checked=true;ev.change();assert.equal(readMode(s),"always");assert.equal(calls,1);s.setItem(KEY,"off");we.storage({key:KEY});assert.equal(input.checked,false);assert.equal(calls,2);});
