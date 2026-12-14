"use strict";
(() => {
  const $ = id => document.getElementById(id);
  const show = (id, text) => { $(id).textContent = text; };
  const sources = ["巡航", "前車 1", "前車 2", "前車 3", "模型"];
  const keys = ["carState", "controlsState", "longitudinalPlan"];
  const settings = {HkgPhase1Assist:["hkg","HKG 輔助"], LowSpeedSteerObserveOnly:["torque","低速轉向觀察"]};
  const cache = new Map();
  let live = false, socket = null, retry = 0, seq = 0, first = null, last = null, rows = [];
  let replay = null, status = "等待資料", generation = 0, nextParams = 0;
  const labels = {
    disabled:"設定關閉", no_trace:"缺規劃資料", inactive:"未生效", unavailable:"條件不符", not_applicable:"車型配置不符",
    waiting:"等待資料", stale:"資料過期", reset:"重設", forced:"強制減速", speed:"速度不在範圍", invalid:"資料無效",
    shadow:"候選成立", direction_or_target:"未持續入彎", qualifying:"確認中", veto:"否決", not_hkg_model:"未使用 HKG 模型濾波",
    unknown_model:"模型來源不支援", unaligned:"資料未對時", baseline_mismatch:"基準不吻合", fault_or_override:"駕駛介入或故障",
    other_constraint:"另有約束", lower_reference:"HKG 降低巡航參考值", tie:"上限相同", not_active_acc:"未使用 ACC",
    curve:"彎道限速", straight:"直線", release:"解除中", invalid_model:"模型資料不足", repeated_model:"影格重複",
    allowed:"允許", recovery:"漸進恢復", existing_stop:"保留停車", inactive_or_reset:"未啟用或已重設", clock:"時間不連續",
    same:"相同", bounded:"限制較嚴", retain_host:"保留原值", prior_outside_bound:"前值超出範圍", missing_sample:"缺相鄰樣本",
    unknown_config:"未確認車型配置", missing_input:"資料不足", invalid_prediction:"預測資料不足", invalid_limit:"限制值無效"
  };
  let detail = null, reading = null, detailRetry = 0;
  function closeDetail(){
    clearTimeout(detailRetry);
    const old=detail;
    detail=reading=null;
    old?.close();
  }
  function startDetail(){
    closeDetail();
    if(!live || socket?.readyState!==1 || document.hidden) return;
    const url=new URL("/ws/ioniq5_observe",location.href);
    url.protocol=location.protocol==="https:"?"wss:":"ws:";
    for(const k of ["turn","dec"]) url.searchParams.set(k,$(k).checked?"1":"0");
    const ws=detail=new WebSocket(url);
    ws.onmessage=e=>{
      if(ws!==detail || typeof e.data!=="string" || e.data.length>4096) return;
      try {
        const v=JSON.parse(e.data);
        if(v.format!=="i5.observe.v2" || !Number.isFinite(v.tick) || v.tick<=0 ||
           !["turn","curve","dec","limits"].every(k=>typeof v[k]?.reason==="string")) throw Error();
        if(reading && reading.tick>=v.tick) return;
        reading={...v,at:performance.now()};
      } catch { reading=null; }
    };
    ws.onerror=()=>ws.close();
    ws.onclose=()=>{
      if(ws!==detail) return;
      detail=reading=null;
      if(live && !document.hidden) detailRetry=setTimeout(startDetail,2500);
    };
  }
  function describe(v,stamp,t,d,blocked){
    if(!v || performance.now()-v.at>600 || Math.abs(stamp-v.tick)>400e6) return null;
    const {turn:a,curve:b,dec:c,limits:l}=v;
    const name=x=>Object.hasOwn(labels,x)?x:"unknown";
    const label=x=>labels[name(x)]||"未知";
    const n=x=>Number.isFinite(x)?x:null;
    const fixed=(x,k=2)=>n(x)===null?"—":x.toFixed(k);
    const km=x=>n(x)===null?"—":fixed(3.6*x,1);
    const nav=["pre","route","vturn","cam","atc","atc2","gas","hda_curve","model","road","section","other"].includes(b.nav)?b.nav:null;
    const model=["internal","usbGpu","jetlink"].includes(a.source)?a.source:null;
    const plan=["lead0","lead1","lead2","cruise","e2e"].includes(b.source)?b.source:null;
    const turnWhy=blocked?"fault_or_override":name(a.reason);
    const extra={
      age_ms:Math.round((stamp-v.tick)/1e6),
      turn:t?{reason:turnWhy,model,base:n(a.baseline),candidate:blocked?null:n(a.candidate)}:null,
      curve:{reason:name(b.reason),status:name(b.status),source:plan,nav,nav_kph:n(b.nav_kph),pre_raw_kph:n(b.pre_raw_kph),
        vturn_kph:n(b.vturn_kph),cruise:n(b.cruise),carrot:n(b.carrot),target:n(b.target),ceiling:n(b.ceiling),
        reference:n(b.reference),target_now:n(b.target_now),lead:b.lead===true,stop:b.stop===true},
      dec:d?{reason:blocked?"fault_or_override":name(c.reason),gas:n(c.gas),actual:n(c.actual),hypothetical:blocked?null:n(c.hypothetical)}:null,
      torque:{reason:blocked?"fault_or_override":name(l.reason),request:n(l.request),host:n(l.host),candidate:blocked?null:n(l.candidate)}
    };
    return {extra, lines:[
      (model||"來源未知")+" · "+label(turnWhy)+"\n基準 "+fixed(a.baseline,6)+" ／ 試算 "+fixed(extra.turn?.candidate,6)+" m⁻¹",
      label(b.reason)+(b.status && b.status!=="inactive"?" · "+label(b.status):"")+"\n巡航 "+km(b.cruise)+" ／ HKG "+km(b.ceiling)+" ／ 規劃目標 "+km(b.target_now)+
      " km/h\n導航 "+(nav||"—")+" ／ PRE 建議 "+fixed(b.pre_raw_kph,1)+" ／ vTurn "+fixed(b.vturn_kph,1)+" km/h",
      label(extra.dec?.reason)+" · 模型機率 "+fixed(c.gas)+"\n規劃 "+fixed(c.actual)+" ／ 假設試算 "+fixed(extra.dec?.hypothetical)+" m/s²",
      label(extra.torque.reason)+" · 請求 "+fixed(l.request,0)+" ／ 主機 "+fixed(l.host,0)+" ／ 試算 "+fixed(extra.torque.candidate,0)
    ]};
  }  function prefs() {
    for (const k of ["turn","dec"]) {
      try { $(k).checked = localStorage.getItem("i5.audit.1."+k) === "1"; } catch {}
      $(k).onchange = () => {
        try { localStorage.setItem("i5.audit.1."+k, $(k).checked ? "1":"0"); } catch {}
        startDetail();paint();
      };
    }
  }
  function displaySettings(p = {}) {
    for (const [name,[id,title]] of Object.entries(settings)) {
      const flag = p[name];
      const value = [1,"1",true].includes(flag) ? "開啟" : [0,"0",false].includes(flag) ? "關閉":"未知";
      show(id, title+" · "+value);
    }
  }
  async function pollSettings() {
    const id = ++generation;
    try {
      const result = await fetch("/api/params_bulk?names="+Object.keys(settings).join(","), {
        cache:"no-store", signal:AbortSignal.timeout(3500)
      });
      if (!result.ok) throw Error();
      const data = await result.json();
      if (generation === id && live) displaySettings(data.ok && data.values || {});
    } catch { if (id === generation) displaySettings(); }
  }
  function clear() {
    rows = []; first = last = null; seq = 0;
    $("export").disabled = true;
    show("count", "已記錄 0 筆");
  }
  function clearLive() {
    reading=null; cache.clear(); generation++; nextParams = 0; displaySettings(); clear();
  }
  function paint() {
    const t = $("turn").checked, d = $("dec").checked;
    const panel = (a,b,c,l) => {
      show("t",t ? a:"觀察關閉"); show("c",b); show("d",d ? c:"觀察關閉"); show("l",l);
    };
    show("status", status);
    if (replay) {
      show("status","離線合成回放 · 僅供比對，未接入車輛");
      panel("入彎候選成立 "+replay.turn+" 幀／"+replay.total+" 幀",
        "現有上限首次生效於第 "+replay.ms+" ms，無實車距離",
        "模型否決 "+replay.veto+" 次，未新增停車請求",
        "主機輸出差異 "+replay.diff+" 幀，Panda 另見回歸報告");
      return;
    }
    if (!live || !keys.every(k => cache.has(k))) return panel(...Array(4).fill("等待資料"));
    const time = performance.now(), items = keys.map(k => cache.get(k));
    const [cs,ct,lp] = items.map(x=>x.decoded);
    const stamps = items.map(x=>x.logMonoTime);
    if (items.some(x=>time-x.at>600) || Math.max(...stamps)-Math.min(...stamps)>200e6)
      return panel(...Array(4).fill("資料過期"));
    if (items.some(x=>!x.valid) || cs.canValid!==true || cs.canTimeout!==false ||
        !Number.isFinite(cs.vEgo) || cs.vEgo<0 || cs.vEgo>100 || !Number.isFinite(ct.desiredCurvature) ||
        Math.abs(ct.desiredCurvature)>.2 || !Number.isInteger(lp.longitudinalPlanSource) ||
        !sources[lp.longitudinalPlanSource]) return panel(...Array(4).fill("資料無效"));
    const source = sources[lp.longitudinalPlanSource], stamp = Math.max(...stamps);
    const risk = cs.steerFaultTemporary || cs.steerFaultPermanent;
    const observed=describe(reading,stamp,t,d,risk||cs.steeringPressed||cs.gasPressed||cs.brakePressed);
    if(observed) {
      observed.lines[1]="規劃來源 "+source+(lp.shouldStop?" · 停車請求":"")+" · "+observed.lines[1];
      panel(...observed.lines);
    } else panel("基準目標 "+ct.desiredCurvature.toFixed(5)+" m⁻¹ · 等候已對時的觀察資料",
      "規劃來源 "+source+(lp.shouldStop?" · 停車請求":"")+" · 等待 HKG 觀察資料",
      "未取得試算 · 本版不支援原生 Sunny DEC",
      (risk?"轉向故障":cs.steeringPressed?"駕駛施力":"未確認 HDA2 與相機端配置")+" · 不推算可用扭力");
    if (last!==null && stamp-last<2e8) return;
    first ??= stamp; last = stamp;
    rows.push({id:++seq,ms:Math.round((stamp-first)/1e6),kph:+(cs.vEgo*3.6).toFixed(2),source,
      target_m_inv:t?+ct.desiredCurvature.toFixed(7):null,dec_available:d?false:null,stop:lp.shouldStop===true,
      driver:cs.steeringPressed===true,fault:!!risk,...(observed?{observe:observed.extra}:{})});
    if (rows.length>600) rows.shift();
    $("export").disabled=false;
    show("count","已記錄 "+rows.length+" 筆 · 最高 600 筆");
  }
  function ingest(buffer) {
    const decoder = window.CarrotRawCapnp;
    if (!(buffer instanceof ArrayBuffer) || buffer.byteLength<12 || buffer.byteLength>1048576) throw Error();
    const bytes = new Uint8Array(buffer), len = bytes[0];
    if (!len || len>32 || len+9>bytes.length) throw Error();
    const name = new TextDecoder().decode(bytes.subarray(1,1+len));
    if (!keys.includes(name)) return;
    const payload = bytes.subarray(1+len);
    if (decoder.framedMessageByteLength(payload)!==payload.length) throw Error();
    const ev = decoder.decodeReplayEvent(payload,name);
    if (ev?.service!==name || !ev.decoded || !Number.isFinite(ev.logMonoTime) || ev.logMonoTime<=0) throw Error();
    const prev = cache.get(name);
    if (prev && prev.logMonoTime===ev.logMonoTime) {
      if (!ev.valid) prev.valid = false;
      return;
    }
    if (prev && prev.logMonoTime>ev.logMonoTime) clearLive();
    cache.set(name, {decoded:ev.decoded,valid:ev.valid===true,logMonoTime:ev.logMonoTime,at:performance.now()});
  }
  function disconnect() {
    closeDetail();clearTimeout(retry); const old = socket; socket=null; old?.close();
    cache.clear(); generation++; displaySettings();
  }
  function connect() {
    if (!live || socket || document.hidden) return;
    if (!window.CarrotRawCapnp || !/^https?:$/.test(location.protocol)) {
      status="無法連線，請由 Carrot Web 開啟"; return;
    }
    const url = new URL("/ws/raw_multiplex",location.href);
    url.protocol = location.protocol==="https:"?"wss:":"ws:";
    url.searchParams.set("services",keys.join(","));
    const s = socket = new WebSocket(url);
    s.binaryType = "arraybuffer";
    s.onopen = () => { if (socket===s) { status="已連線 · 檢查資料時間"; nextParams=0; startDetail(); } };
    s.onmessage = e => {
      if (socket!==s || typeof e.data==="string") return;
      try { ingest(e.data); } catch { cache.clear(); }
    };
    s.onclose = () => {
      if (socket!==s) return;
      disconnect(); status="連線中斷 · 等待重連"; paint();
      if (live) retry=setTimeout(connect,2000);
    };
    s.onerror = () => s.close();
  }
  $("live").onclick=()=>{
    live=!live; replay=null; $("live").textContent=live?"停止連線":"開始連線";
    status=live?"連線中":"連線已停止";
    if (live) {clearLive(); connect();} else disconnect();
    paint();
  };
  $("clear").onclick=()=>{clear();replay=null;status=live?"檢查資料時間":"等待資料";paint();};
  $("file").onchange=async e=>{
    const f=e.target.files[0]; e.target.value="";
    if (!f) return;
    live=false;disconnect();clear();replay=null;$("live").textContent="開始連線";
    const id=generation;
    try {
      if (f.size>4096) throw Error();
      const x=JSON.parse(await f.text());
      if (id!==generation) return;
      const fields=["turn","total","ms","veto","diff"];
      if (x?.format!=="i5.synthetic.v1" || !fields.every(k=>Number.isSafeInteger(x[k]) && x[k]>=0 && x[k]<=1e7) ||
          x.total===0 || x.turn>x.total || x.addedStops!==0) throw Error();
      replay=Object.fromEntries(fields.map(k=>[k,x[k]]));
    } catch { if(id===generation) status="摘要格式錯誤，未載入"; }
    paint();
  };
  $("export").onclick=()=>{
    const data={format:"i5.live.v2",base:"b393db52",clock:"relative monotonic ms",
      units:{kph:"km/h",turn:"1/m",curve:"m/s except *_kph",dec:"m/s^2 except gas probability",torque:"host counts"},rows};
    const url=URL.createObjectURL(new Blob([JSON.stringify(data)],{type:"application/json"}));
    const a=document.createElement("a"); a.href=url; a.download="i5-observe.json";a.click();
    setTimeout(()=>URL.revokeObjectURL(url),5000);
  };
  document.addEventListener("visibilitychange",()=>{if(document.hidden)disconnect();else connect();});
  window.addEventListener("pagehide",disconnect);
  window.addEventListener("pageshow",connect);
  prefs();clear();displaySettings();paint();
  setInterval(()=>{
    if (document.hidden) return;
    if (live && socket?.readyState===1 && performance.now()>=nextParams) {nextParams=performance.now()+5000;pollSettings();}
    paint();
  },200);
})();
