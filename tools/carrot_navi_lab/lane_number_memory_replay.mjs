// Read-only offline replay of decoded modelV2.jsonl.gz by segment. No device IO.
import fs from "node:fs";
import path from "node:path";
import zlib from "node:zlib";
import assert from "node:assert/strict";
import "../../openpilot/selfdrive/carrot/web/js/lane-observe.js";
const core=globalThis.CarrotLaneObserve;
const dir=process.argv[2];if(!dir)throw Error("usage: node lane_number_memory_replay.mjs /path/to/decoded");
const totals={},segments=[];const add=(o,k)=>o[k]=(o[k]||0)+1;
for(const seg of fs.readdirSync(dir).filter(s=>/^\d{2}$/.test(s)).sort()){
 const lines=zlib.gunzipSync(fs.readFileSync(path.join(dir,seg,'modelV2.jsonl.gz'))).toString().trim().split('\n');
 const r={segment:seg},tr=core.createVisualNumberTracker();
 for(const line of lines){const e=JSON.parse(line);const g=e.eventValid?core.geometry(e.data):null,v=core.visualNumbering(g,core.relativePosition(g));const x=tr.observe({model_mono_ns:e.logMonoTimeNs,visual_numbering:v});add(r,'frames');add(r,'raw_'+v.status);add(r,'tracked_'+x.status);if(x.transition)add(r,'adjacent_hypothesis_changes');assert.equal(x.absolute_lane_index,null);assert.equal(x.control_usable,false);if(x.number!==null)assert.equal(x.number,v.number);}
 for(const [k,v] of Object.entries(r))if(k!=='segment')totals[k]=(totals[k]||0)+v;segments.push(r);
}
console.log(JSON.stringify({totals,segments},null,2));
