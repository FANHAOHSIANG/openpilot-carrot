import test from "node:test";
import assert from "node:assert/strict";
import "../js/lane-observe.js";
const {createVisualNumberTracker}=globalThis.CarrotLaneObserve;
const make=(t,n=2,count=3)=>({model_mono_ns:t*1e6,visual_numbering:n===null?null:{status:'visual_corridor_candidate',reference:'visible_edge_bounded_corridor_left_to_right',number:n,count,absolute_lane_index:null,control_usable:false}});
function stable(tr,n=2,count=3,t=1000){for(const dt of [0,200])assert.equal(tr.observe(make(t+dt,n,count)).number,null);return tr.observe(make(t+400,n,count));}
test('three distinct frames spanning 400ms',()=>{const tr=createVisualNumberTracker();assert.equal(stable(tr).number,2)});
test('duplicate cannot acquire',()=>{const tr=createVisualNumberTracker();tr.observe(make(1000));for(let i=0;i<10;i++)assert.equal(tr.observe(make(1000)).number,null);assert.equal(tr.observe(make(1400)).number,null)});
test('adjacent hypothesis requires new dwell; no actual crossing claim',()=>{const tr=createVisualNumberTracker();stable(tr,1,2);assert.equal(tr.observe(make(1600,2,2)).number,null);assert.equal(tr.observe(make(1800,2,2)).number,null);const x=tr.observe(make(2000,2,2));assert.deepEqual(x.transition,{from:1,to:2,kind:'adjacent_hypothesis_change'});assert.equal(x.confirmed_lane_changes,null);assert.equal(tr.observe(make(2000,2,2)).transition,null)});
test('geometry loss immediately clears stable value',()=>{const tr=createVisualNumberTracker();stable(tr);assert.equal(tr.observe(make(1600,null)).number,null);const x=stable(tr,3,3,1800);assert.equal(x.transition,null)});
test('count change discards prior numbering',()=>{const tr=createVisualNumberTracker();stable(tr);const x=stable(tr,1,2,1600);assert.equal(x.number,1);assert.equal(x.transition,null)});
test('gap clears previous numbering',()=>{const tr=createVisualNumberTracker();stable(tr);assert.equal(stable(tr,1,3,2100).transition,null)});
test('timestamp rollback cannot yield valid candidate',()=>{const tr=createVisualNumberTracker();stable(tr);assert.equal(tr.observe(make(1200)).status,'clock_reset');assert.equal(tr.observe(make(1200)).number,null)});
test('duplicate conflicting geometry blocks timestamp',()=>{const tr=createVisualNumberTracker();stable(tr);assert.equal(tr.observe(make(1400,1)).status,'duplicate_conflict');assert.equal(tr.observe(make(1400,2)).number,null)});
test('non-adjacent jump requires fresh acquisition',()=>{const tr=createVisualNumberTracker();stable(tr,1);const x=stable(tr,3,3,1600);assert.equal(x.transition,null);assert.equal(x.number,3)});
test('invalid and missing timestamps clear',()=>{const tr=createVisualNumberTracker();stable(tr);assert.equal(tr.observe({}).number,null);assert.equal(tr.observe(make(1600)).number,null)});
test('manual reset clears',()=>{const tr=createVisualNumberTracker();stable(tr);tr.reset();assert.equal(tr.observe(make(1600)).number,null)});
test('all states are diagnostic only',()=>{const tr=createVisualNumberTracker();for(const s of [make(1000),make(1200),make(1400),make(1600,null)]){const x=tr.observe(s);assert.equal(x.control_usable,false);assert.equal(x.absolute_lane_index,null);assert.equal(x.confirmed_lane_changes,null)}});
