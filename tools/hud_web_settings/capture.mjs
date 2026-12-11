import fs from 'node:fs/promises';
const root=process.argv[2];
const list=await (await fetch('http://127.0.0.1:18954/json/list')).json();
const ws=new WebSocket(list.find(t=>t.type==='page').webSocketDebuggerUrl);
await new Promise((r,j)=>{ws.addEventListener('open',r,{once:true});ws.addEventListener('error',j,{once:true});});
let seq=0;const pending=new Map();
ws.addEventListener('message',e=>{const m=JSON.parse(e.data);const p=pending.get(m.id);if(p){pending.delete(m.id);m.error?p.reject(m.error):p.resolve(m.result);}});
const call=(method,params={})=>new Promise((resolve,reject)=>{const id=++seq;pending.set(id,{resolve,reject});ws.send(JSON.stringify({id,method,params}));});
const pause=ms=>new Promise(r=>setTimeout(r,ms));
const evaluate=async expression=>{const v=await call('Runtime.evaluate',{expression,returnByValue:true});if(v.exceptionDetails)throw Error(v.exceptionDetails.exception?.description);return v.result.value;};
await call('Page.enable');await call('Runtime.enable');await call('Network.enable');
await call('Network.setBlockedURLs',{urls:['https://*','wss://*','ws://*']});
await call('Page.addScriptToEvaluateOnNewDocument',{source:'localStorage.removeItem("carrot_web_lang");window.__CARROT_BOOTSTRAP__={webSettings:{start_page:"home"},deviceLanguage:"zh-CHT",intro:{shouldShow:false}};'});
const report=[];
for(const [w,h] of [[390,844],[1280,900]]){
 await call('Emulation.setDeviceMetricsOverride',{width:w,height:h,deviceScaleFactor:1,mobile:false});
 await call('Page.navigate',{url:'http://127.0.0.1:18953/index.html?mini_hud=off'});await pause(1500);
 await evaluate('document.getElementById("btnSetting").click()');await pause(500);
 await evaluate('document.getElementById("settingTabCarrot").click()');await pause(500);
 await evaluate('document.querySelector(\'button[data-group="DISP_HUD"]\').click()');await pause(800);
 const result=await evaluate('(()=>({lang:document.documentElement.lang,text:document.getElementById("items").innerText,width:document.documentElement.scrollWidth,viewport:innerWidth}))()');
 for(const key of ['C4 直連 HUD','Mac 外接 HUD','啟用 C4 直連 HUD','啟用 Mac 外接 HUD','Mac 加速流光樣式','Mac 特效加速度設定來源','Mac 特效啟動加速度','Mac 特效退出加速度','Mac 特效加速持續時間','1.8 m/s²','1.2 m/s²']){
   if(!result.text.includes(key))throw Error('Missing rendered '+key);
 }
 if(result.width>result.viewport+1)throw Error('Page width overflow');
 await evaluate('(()=>{const es=[...document.querySelectorAll("#items .setting")]; const row=es.find(e=>e.innerText.includes("Mac 加速流光樣式"));if(row)row.scrollIntoView({block:"start"});})()');
 await pause(300);
 const shot=await call('Page.captureScreenshot',{format:'png',captureBeyondViewport:false});
 await fs.writeFile(root+'/web-settings-'+w+'.png',Buffer.from(shot.data,'base64'));
 report.push(result);console.log(w,'ACTUAL_WEB_LABELS_UNITS_AND_NO_OVERFLOW_PASS');
}
await fs.writeFile(root+'/web-browser-verification.json',JSON.stringify({syntheticApi:true,realWebAssets:true,readOnly:true,results:report},null,2));ws.close();
