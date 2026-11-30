import fs from "node:fs";
import path from "node:path";
import zlib from "node:zlib";
import assert from "node:assert/strict";
import "../../openpilot/selfdrive/carrot/web/js/lane-observe.js";
const core=globalThis.CarrotLaneObserve,dir=process.argv[2];if(!dir)throw Error("Provide decoded archive directory");
const read=(seg,name)=>zlib.gunzipSync(fs.readFileSync(path.join(dir,seg,name+".jsonl.gz"))).toString().trim().split("\n").filter(Boolean).map(JSON.parse);
const totals={},segments=[];const inc=(o,k)=>o[k]=(o[k]||0)+1;
for(const seg of fs.readdirSync(dir).filter(s=>/^\d{2}$/.test(s)).sort()){
 const cache={},r={segment:seg};
 const events=[...read(seg,"modelV2"),...read(seg,"carrotNavi")].sort((a,b)=>a.logMonoTimeNs-b.logMonoTimeNs);
 for(const e of events){const now=e.logMonoTimeNs/1e6;core.ingest(cache,{service:e.service,valid:e.eventValid,decoded:e.data,logMonoTime:e.logMonoTimeNs},now);if(e.service!=="modelV2")continue;const s=core.snapshot(cache,now),h=s.lane_hypotheses;inc(r,"frames");inc(r,h.status);if(h.left_adjacent_geometry===true)inc(r,"left_geometry");if(h.right_adjacent_geometry===true)inc(r,"right_geometry");if(h.status==="conditional_only")inc(r,"candidate_count_"+h.conditional_indices.length);assert.equal(h.absolute_lane_index,null);assert.equal(h.control_usable,false);assert.equal(h.physical_lane_count,null);}
 for(const [k,v] of Object.entries(r))if(k!=="segment")totals[k]=(totals[k]||0)+v;segments.push(r);
}console.log(JSON.stringify({totals,segments},null,2));
