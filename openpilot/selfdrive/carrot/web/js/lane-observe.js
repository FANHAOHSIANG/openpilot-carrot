// Read-only diagnostic display. No control request, no navigation ownership.
(function(root){
"use strict";
const DIST=[10,20,30,40,60], MAX_RECORDS=9000;
const finite=n=>typeof n==="number"&&Number.isFinite(n);
const bounded=(v,lo,hi)=>finite(v)&&v>=lo&&v<=hi;
function points(line){
  const x=line?.x,y=line?.y;
  if(!Array.isArray(x)||!Array.isArray(y)||x.length!==y.length||x.length<2||x.length>512)return null;
  if(x.some((v,i)=>!bounded(v,-1,500)||!bounded(y[i],-100,100)||(i>0&&v<=x[i-1])))return null;
  return x.map((v,i)=>[v,y[i]]);
}
function at(p,x){
  if(!p||x<p[0][0]||x>p[p.length-1][0])return null;
  for(let i=0;i<p.length;i++){
    if(p[i][0]===x)return p[i][1];
    if(p[i][0]>x){const [a,b]=p[i-1],[c,d]=p[i];return b+(d-b)*(x-a)/(c-a);}
  }
  return null;
}
function geometry(m){
  const lines=Array.from({length:4},(_,i)=>points(m?.laneLines?.[i]));
  const edges=Array.from({length:2},(_,i)=>points(m?.roadEdges?.[i]));
  const probs=Array.from({length:4},(_,i)=>bounded(m?.laneLineProbs?.[i],0,1)?m.laneLineProbs[i]:null);
  const stds=Array.from({length:2},(_,i)=>bounded(m?.roadEdgeStds?.[i],0,100)?m.roadEdgeStds[i]:null);
  const path=points(m?.position);
  const samples=DIST.map(x=>{
    const l=lines.map((p,i)=>probs[i]!==null&&probs[i]>=.65?at(p,x):null);
    const e=edges.map(p=>at(p,x));const native=at(path,x);
    let reason="inner_unavailable",center=null,width=null,count=null;
    if(l[1]!==null&&l[2]!==null){
      const w=l[2]-l[1]; // model local +y to right; never repair crossed lines
      if(!bounded(w,2.2,5))reason="invalid_width_or_order";
      else if((stds[0]!==null&&stds[0]>0&&stds[0]<=.5&&e[0]!==null&&e[0]>l[1]+.3)||
        (stds[1]!==null&&stds[1]>0&&stds[1]<=.5&&e[1]!==null&&e[1]<l[2]-.3))reason="edge_conflict";
      else{width=w;center=(l[1]+l[2])/2;count=1+Number(l[0]!==null&&bounded(l[1]-l[0],2.2,5))+Number(l[3]!==null&&bounded(l[3]-l[2],2.2,5));reason="dual_line_candidate";}
    }
    return {x_m:x,lane_y_m:l,edge_y_m:e,center_y_m:center,width_m:width,visible_lane_candidates:count,native_y_m:native,reason};
  });
  return {lines,edges,probs,stds,path,samples,control_usable:false};
}
// Diagnostic only: the model-frame origin is not a calibrated vehicle reference point.
// Never extrapolate a look-ahead center back to the origin.
function relativePosition(g){
  const unavailable=reason=>({status:reason,reference:"model_origin_x0",offset_m:null,left_m:null,right_m:null,width_m:null,absolute_lane_index:null,control_usable:false});
  if(!g)return unavailable("no_fresh_model");
  if(!g.probs.slice(1,3).every(p=>bounded(p,.65,1)))return unavailable("low_line_confidence");
  const samples=[0,2,5].map(x=>{
    const l=at(g.lines[1],x),r=at(g.lines[2],x);
    if(!finite(l)||!finite(r))return {reason:"near_geometry_missing"};
    if(!bounded(r-l,2.2,5))return {reason:"invalid_width_or_order"};
    const e=g.edges.map(p=>at(p,x));
    if((bounded(g.stds[0],0,.5)&&g.stds[0]>0&&finite(e[0])&&e[0]>l+.3)||(bounded(g.stds[1],0,.5)&&g.stds[1]>0&&finite(e[1])&&e[1]<r-.3))return {reason:"edge_conflict"};
    return {l,r};
  });
  const bad=samples.find(s=>s.reason);if(bad)return unavailable(bad.reason);
  const {l,r}=samples[0];
  if(l>-.15||r<.15)return unavailable("origin_near_or_outside_boundary");
  const w=r-l;
  if(samples.some(s=>Math.abs((s.r-s.l)-w)>.75))return unavailable("near_width_inconsistent");
  return {status:"local_candidate",reference:"model_origin_x0",offset_m:-(l+r)/2,left_m:-l,right_m:r,width_m:w,absolute_lane_index:null,control_usable:false};
}
function visualNumbering(g,r){
  const none=reason=>({status:reason,number:null,count:null,reference:"visible_edge_bounded_corridor_left_to_right",absolute_lane_index:null,control_usable:false});
  const num=v=>typeof v==="number"&&Number.isFinite(v);
  const between=(v,l,h)=>num(v)&&v>=l&&v<=h;
  const yAt=(line,x)=>{
    if(!Array.isArray(line)||line.length<2)return null;
    for(let i=0;i<line.length;i++){
      const q=line[i];if(!Array.isArray(q)||!num(q[0])||!num(q[1]))return null;
      if(q[0]===x)return q[1];
      if(i&&line[i-1][0]<x&&x<q[0])return line[i-1][1]+(q[1]-line[i-1][1])*(x-line[i-1][0])/(q[0]-line[i-1][0]);
    }return null;
  };
  if(!g||r?.status!=="local_candidate"||r.reference!=="model_origin_x0"||r.control_usable!==false)return none("no_local_geometry");
  if(!Array.isArray(g.probs)||g.probs.length!==4||!g.probs.slice(1,3).every(v=>between(v,.65,1)))return none("inner_confidence");
  if(!Array.isArray(g.stds)||g.stds.length!==2||!g.stds.every(v=>between(v,.01,.35)))return none("edge_confidence");
  if(!Array.isArray(g.lines)||g.lines.length!==4||!Array.isArray(g.edges)||g.edges.length!==2)return none("missing_geometry");
  let first=null;
  for(const x of [0,2,5,10,20]){
    const l=yAt(g.lines[1],x),rr=yAt(g.lines[2],x),e=g.edges.map(p=>yAt(p,x));
    if(!num(l)||!num(rr)||!e.every(num)||!between(rr-l,2.2,5))return none("missing_or_invalid_geometry");
    if(x===0&&(l>-.15||rr<.15))return none("origin_near_boundary");
    let left=l,right=rr,li=0,ri=0;
    for(const i of [0,3]){
      if(!between(g.probs[i],0,1))return none("outer_confidence_unknown");
      if(g.probs[i]<.65)continue;
      const v=yAt(g.lines[i],x);
      if(!num(v)||!between(i===0?l-v:v-rr,2.2,5))return none("outer_line_inconsistent");
      if(i===0){left=v;li=1;}else{right=v;ri=1;}
    }
    if(Math.abs(e[0]-left)>.45||Math.abs(e[1]-right)>.45)return none("edges_not_closed");
    const widths=[...(li?[l-left]:[]),rr-l,...(ri?[right-rr]:[])];
    if(!first)first={li,ri,widths};
    else if(first.li!==li||first.ri!==ri||widths.some((w,i)=>Math.abs(w-first.widths[i])>.75))return none("corridor_inconsistent");
  }
  return {...none("visual_corridor_candidate"),number:first.li+1,count:1+first.li+first.ri};
}
function compareNumbering(v,c){
  const count=Number.isInteger(c?.count)&&c.count>=1&&c.count<=32&&c.control_usable===false?c.count:null;
  return {...v,map_icon_count:count,association:v.number===null?"no_visual_number":count===null?"no_map_icons":count===v.count?"count_agrees_unmapped":"count_differs",mapped_target_lane:null,absolute_lane_index:null,control_usable:false};
}
function decodeWire(buffer,decoder){
  const bytes=new Uint8Array(buffer);
  if(bytes.length<12||bytes.length>1024*1024)throw new Error("invalid frame size");
  const n=bytes[0];if(n<1||n>32||n+9>bytes.length)throw new Error("invalid prefix");
  const service=new TextDecoder().decode(bytes.subarray(1,1+n));
  if(!["modelV2","carrotNavi","carState","controlsState"].includes(service))return null;
  const payload=bytes.subarray(n+1);
  if(decoder.framedMessageByteLength(payload)!==payload.length)throw new Error("incomplete event");
  const event=decoder.decodeReplayEvent(payload,service,"",null,true);
  return event&&event.service===service&&finite(event.logMonoTime)&&event.logMonoTime>0?event:null;
}
function laneStatusAllowed(st,c){
  if(st?.offRoute!==false)return false;
  if(c?.carrier!=="navigation_status")return c?.carrier===undefined&&st?.guidanceActive===true;
  const x=c.road_context, bounded=(v,m)=>Number.isInteger(v)&&v>=0&&v<=m;
  return c.source==="amap_link_14"&&st.routePresent===true&&x?.same_source_geometry===true&&bounded(x.route_id,4294967295)&&["segment_index","link_index","point_index"].every(k=>bounded(x[k],50000));
}
function mapCandidate(nav,elapsed){
  const x=nav?.decoded?.amapLaneCandidate,st=nav?.decoded?.navigationStatus;
  if(nav?.decoded?.connected!==true||st?.offRoute!==false||x?.valid!==true||
    !finite(x.deadlineMonoTimeNanos)||!finite(nav.logMonoTime)||!finite(elapsed)||elapsed<0||
    x.deadlineMonoTimeNanos<=nav.logMonoTime+elapsed*1e6||x.deadlineMonoTimeNanos-nav.logMonoTime>2e9||
    typeof x.fieldsJson!=="string"||x.fieldsJson.length>8192)return null;
  try{
    const c=JSON.parse(x.fieldsJson),n=c?.count,rows=c?.lanes;
    if(!laneStatusAllowed(st,c)||!["amap_auto_13012","amap_link_14"].includes(c?.source)||c.control_input!==false||c.absolute_mapping_verified!==false||
      !Number.isInteger(n)||n<1||n>32||!Array.isArray(rows)||rows.length!==n||
      rows.some((r,i)=>r?.index!==i||![true,false,null].includes(r.advised)))return null;
    return {source:c.source,count:n,advised_count:rows.filter(r=>r.advised===true).length,unknown_count:rows.filter(r=>r.advised===null).length,lanes:rows,carrier:c.carrier??null,road_context:c.carrier==="navigation_status"?c.road_context:null,control_usable:false};
  }catch(_){return null;}
}
function optimalCodes(source,rows){
  if(source!=="amap_link_14"||!Array.isArray(rows)||!rows.length||rows.length>32||
    !rows.every(r=>r&&Number.isInteger(r.optimal_code)&&r.optimal_code>=0&&r.optimal_code<=255&&Number.isInteger(r.front_code)&&r.front_code>=0&&r.front_code<=255&&r.advised===(r.front_code!==255)&&(r.optimal_code===255||r.advised===true)))return null;
  return rows.map(r=>r.optimal_code);
}
function lanePairDisplay(s) {
  const finite = x => typeof x==="number" && Number.isFinite(x);
  const c=s?.map_candidate, r=s?.relative_position, near=s?.geometry?.samples?.[0];
  const valid=c?.control_usable===false && ["amap_auto_13012","amap_link_14"].includes(c.source) &&
    Number.isInteger(c.count)&&c.count>=1&&c.count<=32&&Array.isArray(c.lanes)&&c.lanes.length===c.count&&
    c.lanes.every((x,i)=>x?.index===i&&[true,false,null].includes(x.advised));
  const local=r?.status==="local_candidate"&&r.reference==="model_origin_x0"&&r.control_usable===false&&
    finite(r.offset_m)&&finite(r.width_m)&&r.width_m>=2.2&&r.width_m<=5&&Math.abs(r.offset_m)<=r.width_m/2 &&
    Number.isInteger(near?.visible_lane_candidates)&&near.visible_lane_candidates>=1&&near.visible_lane_candidates<=3&&near.reason==="dual_line_candidate";
  const close=finite(s?.model_nav_message_delta_ms)&&Math.abs(s.model_nav_message_delta_ms)<=250;
  const codes=valid?optimalCodes(c.source,c.lanes):null;
  const icons=valid?c.lanes.map((x,i)=>({number:x.index+1,advised:x.advised,optimal_candidate:codes===null?null:codes[i]!==255})):[];
  return {icons,source:valid?c.source:null,positive_icons:icons.filter(x=>x.advised===true).map(x=>x.number),
    optimal_icons:codes===null?null:icons.filter(x=>x.optimal_candidate===true).map(x=>x.number),optimal_semantics_verified:false,
    local_offset_m:local?r.offset_m:null,local_width_m:local?r.width_m:null,visible_count:local?near.visible_lane_candidates:null,
    status:!valid?"no_candidate":!local?"no_local_geometry":!close?"time_mismatch":"co_observed_unmapped",
    absolute_lane_index:null,mapped_target_lane:null,control_usable:false};
}
function duplicateNavInvalid(old,event) {
  if(event?.service!=="carrotNavi")return false;
  const a=old?.decoded,b=event?.decoded;
  if(event.valid!==true||b?.connected!==true||b?.navigationStatus?.offRoute===true)return true;
  const keys=["sessionId","generation","navigationStatus","laneCurrent","amapLaneCandidate"];
  return keys.some(k=>JSON.stringify(a?.[k])!==JSON.stringify(b?.[k]));
}
// Local observation continuity; never a physical lane or crossing estimate.
function createLocalLaneTracker() {
  let last=null, first=null, count=0;
  const reset=()=>{last=null;first=null;count=0;};
  const output=(status, extra={})=>({status,frames:count,span_ms:last&&first?(last.t-first.t)/1e6:0,
    absolute_lane_index:null,confirmed_lane_changes:null,control_usable:false,...extra});
  function observe(s) {
    const t=s?.model_mono_ns,r=s?.relative_position;
    if(!Number.isSafeInteger(t)||t<=0||r?.status!=="local_candidate"||r.reference!=="model_origin_x0"||r.control_usable!==false||
      ![r.offset_m,r.width_m,r.left_m,r.right_m].every(Number.isFinite)||r.width_m<2.2||r.width_m>5||
      r.left_m<.15||r.right_m<.15||Math.abs(r.left_m+r.right_m-r.width_m)>.05||Math.abs((r.left_m-r.right_m)/2-r.offset_m)>.05){reset();return output("unavailable");}
    if(last&&t===last.t){if(r.offset_m!==last.offset||r.width_m!==last.width){reset();return output("duplicate_conflict");}return output(count>=3&&last.t-first.t>=400e6?"continuous":"acquiring",{offset_m:last.offset});}
    const cur={t,offset:r.offset_m,width:r.width_m};
    let reason="acquiring";
    if(last){const dt=t-last.t;
      if(dt<0){reset();reason="clock_reset";}
      else if(dt>600e6){reset();reason="gap_reset";}
      else if(Math.abs(cur.offset-last.offset)>.75||Math.abs(cur.width-last.width)>.75){reset();reason="geometry_reset";}
    }
    if(!last)first=cur;
    last=cur;count=Math.min(count+1,1e6);
    return output(count>=3&&last.t-first.t>=400e6?"continuous":reason,{offset_m:cur.offset});
  }
  return {observe,reset};
}
function createVisualNumberTracker(){
  let last=null,pending=null,stable=null,blocked=null;
  const reset=()=>{last=null;pending=null;stable=null;blocked=null;};
  const out=(status,number=null,count=null,transition=null)=>({status,number,count,transition,absolute_lane_index:null,confirmed_lane_changes:null,control_usable:false});
  function observe(s){
    const t=s?.model_mono_ns,v=s?.visual_numbering;
    if(!Number.isSafeInteger(t)||t<=0){reset();return out("unavailable");}
    const valid=v?.status==="visual_corridor_candidate"&&v.reference==="visible_edge_bounded_corridor_left_to_right"&&v.control_usable===false&&v.absolute_lane_index===null&&Number.isInteger(v.count)&&v.count>=1&&v.count<=3&&Number.isInteger(v.number)&&v.number>=1&&v.number<=v.count;
    if(last&&t<last.t){reset();blocked=t;return out("clock_reset");}
    if(blocked===t)return out("duplicate_conflict");
    if(last&&t===last.t){
      if(!valid||last.number!==v.number||last.count!==v.count){reset();blocked=t;return out("duplicate_conflict");}
      return pending&&stable&&pending.number===stable.number&&pending.count===stable.count&&pending.frames>=3&&t-pending.first>=400e6?out("stable_candidate",stable.number,stable.count):out("acquiring");
    }
    if(!valid){reset();blocked=t;return out("unavailable");}
    if(last&&t-last.t>600e6)reset();
    if(last&&last.count!==v.count){pending=null;stable=null;}
    if(stable&&Math.abs(stable.number-v.number)>1){stable=null;pending=null;}
    if(!pending||pending.number!==v.number||pending.count!==v.count)pending={number:v.number,count:v.count,first:t,frames:0};
    pending.frames=Math.min(pending.frames+1,1000000);last={t,number:v.number,count:v.count};
    if(pending.frames<3||t-pending.first<400e6)return out("acquiring");
    const transition=stable&&stable.count===v.count&&Math.abs(stable.number-v.number)===1?{from:stable.number,to:v.number,kind:"adjacent_hypothesis_change"}:null;
    stable={number:v.number,count:v.count};
    return out("stable_candidate",v.number,v.count,transition);
  }
  return {observe,reset};
}
function laneHypotheses(g,r,c,delta){
  const count=c?.control_usable===false&&["amap_link_14","amap_auto_13012"].includes(c.source)&&Number.isInteger(c.count)&&c.count>=1&&c.count<=32?c.count:null;
  const out={status:"no_local_geometry",reference:"conditional_left_to_right",map_source:count===null?null:c.source,map_icon_count:count,physical_lane_count:null,all_icon_indices:count===null?[]:Array.from({length:count},(_,i)=>i+1),conditional_indices:[],left_adjacent_geometry:null,right_adjacent_geometry:null,left_edge_gap_m:null,right_edge_gap_m:null,assumptions:["icon_count_equals_same_direction_lane_count","observed_adjacent_geometry_is_same_direction_drivable_lane"],absolute_lane_index:null,mapped_target_lane:null,control_usable:false};
  if(!g||r?.status!=="local_candidate"||r.reference!=="model_origin_x0"||r.control_usable!==false)return out;
  const finite=x=>typeof x==="number"&&Number.isFinite(x);
  const bounded=(x,a,b)=>finite(x)&&x>=a&&x<=b;
  const at=(p,x)=>{if(!Array.isArray(p))return null;for(let i=0;i<p.length;i++){const q=p[i];if(!Array.isArray(q)||!q.every(finite))return null;if(q[0]===x)return q[1];if(i&&p[i-1][0]<x&&x<q[0])return p[i-1][1]+(q[1]-p[i-1][1])*(x-p[i-1][0])/(q[0]-p[i-1][0]);}return null;};
  if(!Array.isArray(g.lines)||g.lines.length!==4||!Array.isArray(g.probs)||g.probs.length!==4||!Array.isArray(g.edges)||g.edges.length!==2||!Array.isArray(g.stds)||g.stds.length!==2||!g.probs.slice(1,3).every(x=>bounded(x,.65,1)))return out;
  const xs=[0,2,5,10,20],rows=xs.map(x=>({lines:g.lines.map(p=>at(p,x)),edges:g.edges.map(p=>at(p,x))}));
  if(rows.some(q=>!finite(q.lines[1])||!finite(q.lines[2])||!bounded(q.lines[2]-q.lines[1],2.2,5)))return out;
  if(rows.some(q=>Math.abs((q.lines[2]-q.lines[1])-(rows[0].lines[2]-rows[0].lines[1]))>.75))return {...out,status:"inner_width_varies"};
  for(const side of [0,1]){
    const i=side===0?0:3,inner=side===0?1:2,sign=side===0?1:-1;
    const widths=rows.map(q=>finite(q.lines[i])?sign*(q.lines[inner]-q.lines[i]):null);
    const adjacent=bounded(g.probs[i],.65,1)&&widths.every(w=>bounded(w,2.2,5)&&Math.abs(w-widths[0])<=.75);
    const edgeGaps=rows.map(q=>finite(q.edges[side])?sign*(q.lines[inner]-q.edges[side]):null);
    const edgeValid=bounded(g.stds[side],.01,.35)&&edgeGaps.every(v=>finite(v)&&v>=-.3);
    const conflict=adjacent&&edgeValid&&edgeGaps.some((v,j)=>v<widths[j]-.3);
    out[side===0?"left_adjacent_geometry":"right_adjacent_geometry"]=adjacent&&!conflict?true:null;
    out[side===0?"left_edge_gap_m":"right_edge_gap_m"]=edgeValid?edgeGaps[0]:null;
    if(conflict)return {...out,status:"outer_edge_conflict"};
  }
  if(count===null)return {...out,status:"local_evidence_only"};
  if(!finite(delta)||Math.abs(delta)>250)return {...out,status:"time_mismatch"};
  const lo=out.left_adjacent_geometry===true?2:1,hi=count-(out.right_adjacent_geometry===true?1:0);
  if(lo>hi)return {...out,status:"conditional_count_conflict"};
  return {...out,status:"conditional_only",conditional_indices:out.all_icon_indices.filter(i=>i>=lo&&i<=hi)};
}
function snapshot(cache,now){
  const fresh=(k,ttl)=>{const v=cache[k];return v&&v.event.valid===true&&now>=v.received&&now-v.received<=ttl?v.event:null};
  const model=fresh("modelV2",600),nav=fresh("carrotNavi",1500),car=fresh("carState",600),ctrl=fresh("controlsState",600);
  const geom=model?geometry(model.decoded):null;
  let lane=null,navReason=nav?"no_lane":"stale_or_disconnected";
  if(nav&&nav.decoded?.connected===true&&nav.decoded?.navigationStatus?.guidanceActive===true&&nav.decoded?.navigationStatus?.offRoute===false){
    const a=nav.decoded.laneCurrent,meta=a?.meta;
    const age=meta&&finite(meta.receivedMonoTimeNanos)?(nav.logMonoTime-meta.receivedMonoTimeNanos)/1e6:null;
    const elapsed=now-cache.carrotNavi.received;
    if(a?.present===true&&a.visible===true&&Number.isInteger(a.count)&&a.count>0&&a.count<=32&&age!==null&&age>=0&&age+elapsed<=6000){
      lane={count:a.count,distance_m:bounded(a.distanceM,0,2000000)?a.distanceM:null,
        available_raw:Array.isArray(a.available)&&a.available.length===a.count&&a.available.every(v=>Number.isInteger(v)&&v>=-32768&&v<=32767)?a.available.slice():[],
        receipt_age_ms:Math.round(age+elapsed),source_wall_ms:meta.sourceTimestampMillis||null,received_mono_ns:meta.receivedMonoTimeNanos};
      navReason="lane_present";
    }else if(a?.present===true&&a.visible===true)navReason="invalid_or_expired_lane";
  }
  const gap=model&&nav?(model.logMonoTime-nav.logMonoTime)/1e6:null;
  const laneGap=model&&lane?(model.logMonoTime-lane.received_mono_ns)/1e6:null;
  const carGap=model&&car?Math.abs(model.logMonoTime-car.logMonoTime)/1e6:null;
  const ctrlGap=model&&ctrl?Math.abs(model.logMonoTime-ctrl.logMonoTime)/1e6:null;
  const rel=relativePosition(geom),mc=nav?mapCandidate(nav,now-cache.carrotNavi.received):null;
  return {geometry:geom,relative_position:rel,map_candidate:mc,visual_numbering:compareNumbering(visualNumbering(geom,rel),mc),lane_hypotheses:laneHypotheses(geom,rel,mc,gap),lane,nav_reason:navReason,nav_connected:nav?.decoded?.connected===true,
    model_mono_ns:model?.logMonoTime??null,nav_mono_ns:nav?.logMonoTime??null,
    model_nav_message_delta_ms:gap===null?null:Math.round(gap),
    model_lane_receipt_delta_ms:laneGap===null?null:Math.round(laneGap),
    speed_kph:carGap!==null&&carGap<=250&&car.decoded?.canValid===true&&bounded(car.decoded?.vEgo,0,100)?car.decoded.vEgo*3.6:null,
    steering_deg:carGap!==null&&carGap<=250&&car.decoded?.canValid===true&&bounded(car.decoded?.steeringAngleDeg,-1000,1000)?car.decoded.steeringAngleDeg:null,
    desired_curvature:ctrlGap!==null&&ctrlGap<=250&&bounded(ctrl.decoded?.desiredCurvature,-2,2)?ctrl.decoded.desiredCurvature:null,
    phone_clock_alignment_verified:false,absolute_lane_index:null,control_usable:false};
}
function ingest(cache,event,received){
  if(!event||!finite(received))return;
  const old=cache[event.service];
  if(old&&event.logMonoTime<old.event.logMonoTime){for(const key of Object.keys(cache))delete cache[key];}
  // A missing legacy lane does not invalidate an independent AMap candidate.
  // Equal timestamps never refresh receipt time; conflicting payloads invalidate.
  if(old&&event.logMonoTime===old.event.logMonoTime){
    if(event.valid!==true||duplicateNavInvalid(old.event,event))cache[event.service]={event:{...event,valid:false},received:old.received};
    return;
  }
  cache[event.service]={event,received};
}

function presentation(s,mode){
  const lane=s?.lane;
  const valid=lane!=null&&Number.isInteger(lane.count)&&lane.count>=1&&lane.count<=32;
  const modeValue=["off","auto","always"].includes(mode)?mode:"off";
  const near=s?.geometry?.samples?.[0];
  return {visible:modeValue==="always"||(modeValue==="auto"&&(valid||s?.map_candidate!=null)),
    event_active:valid, mode:modeValue, count:valid?lane.count:null,
    distance_m:valid?lane.distance_m:null,
    raw_flags:valid&&Array.isArray(lane.available_raw)&&lane.available_raw.length===lane.count?lane.available_raw.slice():[],
    visual_count:near?.visible_lane_candidates??null,
    visual_width_m:near?.width_m??null,
    // Source semantics and absolute lane association are not verified.
    recommended_lane:null,absolute_lane_index:null,control_usable:false,
    recommendation_status:valid?(lane.available_raw?.length===lane.count?"raw_flags_unverified":"no_recommendation_data"):"no_active_guidance"};
}

function boot(doc,win){
  const $=id=>doc.getElementById(id);
  const cache={};let socket=null,enabled=false,recording=false,records=[],dropped=0,lastRecord=null,retry=0,decodeErrors=0;
  const status=$("status"),canvas=$("plot"),ctx=canvas.getContext("2d"),tracker=createLocalLaneTracker(),numberTracker=createVisualNumberTracker();
  function clear(){tracker.reset();numberTracker.reset();$("localContinuity").textContent="—";for(const k of Object.keys(cache))delete cache[k];$("guidePanel").hidden=$("displayMode").value!=="always";$("lanes").replaceChildren();$("nav").textContent="—";$("distance").textContent="—";$("guideStatus").textContent="無有效車道引導";$("guideNote").textContent="等待引導";$("matchStatus").textContent="等待雙來源";$("mapCandidate").textContent="—";$("candidateIcons").replaceChildren();$("pairStatus").textContent="無有效推薦圖示資料";}
  function disconnect(){win.clearTimeout(retry);retry=0;const s=socket;socket=null;if(s)s.close();clear();}
  function connect(){
    if(!enabled||doc.hidden||socket)return;
    if(!win.CarrotRawCapnp){status.textContent="缺少原生解碼器，請確認 C4 版本";return;}
    const url=new URL("/ws/raw_multiplex",win.location.href);url.protocol=win.location.protocol==="https:"?"wss:":"ws:";
    url.searchParams.set("services","modelV2,carrotNavi,carState,controlsState");
    const s=new WebSocket(url);socket=s;s.binaryType="arraybuffer";
    s.onopen=()=>{if(socket===s)status.textContent="已連線 · 等待資料";};
    s.onmessage=e=>{if(socket!==s||typeof e.data==="string")return;try{const ev=decodeWire(e.data,win.CarrotRawCapnp);if(ev){if((cache[ev.service]&&ev.logMonoTime<cache[ev.service].event.logMonoTime)||(ev.service==="modelV2"&&ev.valid!==true)){tracker.reset();numberTracker.reset();}ingest(cache,ev,win.performance.now());}}catch(_){decodeErrors++;clear();}};
    s.onclose=()=>{if(socket!==s)return;socket=null;clear();status.textContent="連線中斷";if(enabled&&!doc.hidden)retry=win.setTimeout(connect,2000);};
    s.onerror=()=>s.close();
  }
  function draw(g){
    const W=canvas.width,H=canvas.height;
    ctx.clearRect(0,0,W,H);ctx.fillStyle="#17212a";ctx.fillRect(0,0,W,H);
    const X=y=>W/2+y*W/24,Y=x=>H-20-x*(H-32)/60;
    ctx.lineWidth=1;ctx.font="13px system-ui";ctx.fillStyle="#8194a7";
    for(const x of DIST){ctx.strokeStyle="#354553";ctx.beginPath();ctx.moveTo(0,Y(x));ctx.lineTo(W,Y(x));ctx.stroke();ctx.fillText(x+"m",8,Y(x)-3);}
    function line(p,color,dash=[],width=2){
      if(!p)return;ctx.save();ctx.strokeStyle=color;ctx.lineWidth=width;ctx.setLineDash(dash);ctx.beginPath();
      for(let i=0;i<p.length;i++){let [x,y]=p[i];if(i===0)ctx.moveTo(X(y),Y(x));else ctx.lineTo(X(y),Y(x));}
      ctx.stroke();ctx.restore();
    }
    if(g){
      g.edges.forEach((p,i)=>line(p,g.stds[i]!==null&&g.stds[i]>0&&g.stds[i]<=.5?"#fa8c86":"#82696a",[6,5]));
      g.lines.forEach((p,i)=>line(p,g.probs[i]!==null&&g.probs[i]>=.65?"#e6d283":"#65717b",[5,4]));
      line(g.path,"#64aaff",[],3);
      for(let i=1;i<g.samples.length;i++){const a=g.samples[i-1],b=g.samples[i];if(a.center_y_m!==null&&b.center_y_m!==null)line([[a.x_m,a.center_y_m],[b.x_m,b.center_y_m]],"#61dfae",[],3);}
    }
    ctx.fillStyle="#e8edf1";ctx.fillRect(X(0)-10,H-29,20,26);
  }
  const fmt=(v,d=1)=>finite(v)?v.toFixed(d):"—";
  function update(){
    const t=win.performance.now(),s=snapshot(cache,t),p=presentation(s,$("displayMode").value),continuity=tracker.observe(s),numberMemory=numberTracker.observe(s);
    const vn=s.visual_numbering;
    $("localContinuity").textContent=(continuity.status==="continuous"?"局部連續 "+(continuity.span_ms/1000).toFixed(1)+" s":continuity.status==="unavailable"?"局部定位不可用":"重新建立局部觀察")+
      (numberMemory.number!==null?" · 自編穩定候選 "+numberMemory.number+"/"+numberMemory.count+"（未驗證）":vn.number!==null?" · 自編候選確認中":" · 自編未知");
    
    $("guidePanel").hidden=!p.visible;
    $("guideStatus").textContent=p.event_active?"導航車道引導":"無有效車道引導";
    $("guideNote").textContent=p.recommendation_status==="no_recommendation_data"?"推薦車道尚未傳入 C4":p.recommendation_status==="raw_flags_unverified"?"車道旗標語意未驗證":"等待引導";
    $("matchStatus").textContent=p.event_active&&p.visual_count!==null?"地圖與視覺同時可見 · 尚未空間匹配":"等待雙來源";
    const mc=s.map_candidate,pair=lanePairDisplay(s); $("mapCandidate").textContent=mc?mc.source+" · 推薦候選 "+mc.advised_count+"/"+mc.count+" · 未知 "+mc.unknown_count+" · 尚未配對":"—";
    const icons=$("candidateIcons");icons.replaceChildren();
    for(const item of pair.icons){const tile=doc.createElement("span");tile.className="tile";tile.textContent="圖示 "+item.number+" · "+(item.advised===true?"推薦":item.advised===false?"未推薦":"未知")+(item.optimal_candidate===true?" · 最佳碼候選（未驗證）":"");tile.style.borderColor=item.advised===true?"#61dfae":"#65788c";icons.append(tile);}
    $("pairStatus").textContent=({no_candidate:"無有效推薦圖示資料",no_local_geometry:"局部視覺幾何不足",time_mismatch:"導航與視覺時間未對齊",co_observed_unmapped:"雙來源時間接近 · 空間未配對"})[pair.status]+(s.lane_hypotheses.status==="conditional_only"?" · 假設候選 "+s.lane_hypotheses.conditional_indices.map(i=>"L"+i).join("/")+"（圖示數及同向假設未驗證）":s.lane_hypotheses.status==="conditional_count_conflict"?" · 圖示數與幾何假設衝突":"")+(vn.number!==null?" · "+({count_agrees_unmapped:"數量吻合，未空間配對",count_differs:"圖示數與視覺數不同",no_map_icons:"未取得地圖圖示"})[vn.association]:"");
    
    if(socket?.readyState===1)status.textContent=s.geometry?"即時 C4 視覺 · 只讀":"等待有效 C4 視覺";
    $("nav").textContent=s.lane?s.lane.count+" 車道":s.nav_connected?"暫無有效車道引導":"導航未連線";
    $("distance").textContent=s.lane&&s.lane.distance_m!==null?s.lane.distance_m+" m":"—";
    const strip=$("lanes");strip.replaceChildren();
    if(s.lane){for(let i=0;i<s.lane.count;i++){
      const tile=doc.createElement("span");const flag=s.lane.available_raw[i];
      tile.className="tile";tile.textContent=(i+1)+"｜"+(flag===undefined?"—":flag);strip.append(tile);
    }}
    const near=s.geometry?.samples[0];$("vision").textContent=near?.visible_lane_candidates==null?"—":near.visible_lane_candidates+" 條候選";
    $("width").textContent=fmt(near?.width_m,2)+" m";
    const rel=s.relative_position; $("relativeOffset").textContent=finite(rel.offset_m)?fmt(rel.offset_m,2)+" m（+右 / −左）":"—";
    $("relativeClearance").textContent=finite(rel.left_m)&&finite(rel.right_m)?fmt(rel.left_m,2)+" / "+fmt(rel.right_m,2)+" m":"—";
    $("relativeStatus").textContent=({local_candidate:"局部候選，未校正車身參考點",no_fresh_model:"等待新鮮模型",low_line_confidence:"車道線可信度不足",near_geometry_missing:"近端幾何不足",invalid_width_or_order:"車道寬度或順序異常",edge_conflict:"道路邊界衝突",origin_near_or_outside_boundary:"原點接近或超出邊界",near_width_inconsistent:"近端寬度不一致"})[rel.status]||"不可用";
    $("probs").textContent=s.geometry?s.geometry.probs.map(p=>fmt(p,2)).join(" / "):"—";
    $("edges").textContent=s.geometry?s.geometry.stds.map(p=>fmt(p,2)).join(" / "):"—";
    $("delta").textContent=fmt(s.model_nav_message_delta_ms,0)+" ms";
    $("laneage").textContent=s.lane?fmt(s.model_lane_receipt_delta_ms,0)+" ms":"—";
    $("speed").textContent=fmt(s.speed_kph)+" km/h";
    $("steer").textContent=fmt(s.steering_deg)+"°";
    $("curvature").textContent=fmt(s.desired_curvature,6);
    draw(s.geometry);
    if(recording&&s.model_mono_ns!==null&&s.model_mono_ns!==lastRecord){
      lastRecord=s.model_mono_ns;
      if(records.length<MAX_RECORDS){
        records.push({schema:3,wall_ms:Date.now(),...s,presentation:p,lane_pair:pair,local_continuity:continuity,visual_number_memory:numberMemory,geometry:s.geometry?{samples:s.geometry.samples,probs:s.geometry.probs,stds:s.geometry.stds}:null});
      }else{dropped++;recording=false;$("record").textContent="紀錄已滿";}
    }
    $("count").textContent=records.length+" 筆"+(dropped?"（上限停止）":"")+" · 解碼失敗 "+decodeErrors;
  }
  const hudMode=$("mainHudMode");if(hudMode){try{hudMode.value=win.localStorage.getItem("carrot.laneHudObserve.v1")||"off";}catch(_){}hudMode.onchange=()=>{try{win.localStorage.setItem("carrot.laneHudObserve.v1",hudMode.value);}catch(_){status.textContent="無法儲存主 HUD 設定";}};}
  $("connect").onclick=()=>{enabled=!enabled;if(enabled){$("connect").textContent="停止連線";connect();}else{disconnect();$("connect").textContent="開始連線";status.textContent="已停止";}};
  $("displayMode").onchange=()=>update();
  $("record").onclick=()=>{if(records.length>=MAX_RECORDS)return;recording=!recording;$("record").textContent=recording?"停止紀錄":"開始紀錄";};
  $("export").onclick=()=>{
    if(!records.length)return;const blob=new Blob([records.map(r=>JSON.stringify(r)).join("\n")+"\n"],{type:"application/x-ndjson"});
    const href=URL.createObjectURL(blob),a=doc.createElement("a");a.href=href;a.download="carrot-lane-observe-"+Date.now()+".jsonl";a.click();win.setTimeout(()=>URL.revokeObjectURL(href),2000);
  };
  doc.addEventListener("visibilitychange",()=>{if(doc.hidden){disconnect();status.textContent="頁面隱藏，已暫停";}else if(enabled)connect();});
  win.addEventListener("pagehide",()=>{enabled=false;disconnect();});
  win.setInterval(update,200);update();
}
root.CarrotLaneObserve={points,at,geometry,relativePosition,decodeWire,snapshot,ingest,presentation,lanePairDisplay,duplicateNavInvalid,createLocalLaneTracker,optimalCodes,laneStatusAllowed,visualNumbering,compareNumbering,createVisualNumberTracker,laneHypotheses};
if(typeof document!=="undefined")document.addEventListener("DOMContentLoaded",()=>{if(document.getElementById("plot")&&document.getElementById("displayMode"))boot(document,window);});
})(globalThis);
