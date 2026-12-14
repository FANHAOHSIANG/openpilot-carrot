"""Chromium + real serialized B messages through a local WebSocket double. No external requests."""
import json, os, sys
from pathlib import Path
from playwright.sync_api import sync_playwright
from openpilot.cereal import log

WEB=Path('openpilot/selfdrive/carrot/web')
summary=Path(sys.argv[1])
with sync_playwright() as api:
  browser=api.chromium.launch(executable_path=os.getenv('CHROME_BIN'),args=['--no-sandbox'])
  page=browser.new_page(viewport={'width':375,'height':800},accept_downloads=True)
  errors=[]
  calls=[]
  page.on('pageerror',lambda e: errors.append(str(e)))
  def handle(route):
    req=route.request
    calls.append((req.method,req.url.split('?')[0]))
    assert req.method=='GET' and req.url.startswith('https://offline.invalid/')
    if '/api/params_bulk?' in req.url:
      return route.fulfill(json={'ok':True,'values':dict(HkgPhase1Assist=True,LowSpeedSteerObserveOnly=0)})
    path=WEB/req.url.split('offline.invalid/')[1]
    route.fulfill(path=str(path)) if path.is_file() else route.fulfill(status=404)
  page.route('**/*',handle)
  page.add_init_script('''window.opens=0;window.WebSocket=class {
    constructor(url){
      this.url=String(url);
      if(this.url.includes("ioniq5_observe")) window.details=this;
      else {window.opens++;window.socket=this}
      this.readyState=1;setTimeout(()=>this.onopen?.(),10)
    }
    close(){this.readyState=3;this.onclose()}
  };''')
  page.goto('https://offline.invalid/ioniq5-observe.html')
  def check(ok,label):
    if not ok: raise AssertionError((label,page.locator('body').inner_text(),errors))
    print('PASS',label)
  def wait(t):
    page.wait_for_function('(t)=>document.body.innerText.includes(t)',arg=t,timeout=4500)
  def emit(ms,valid=True,source='lead0'):
    packets=[]
    for key in ('carState','controlsState','longitudinalPlan'):
      msg=log.Event.new_message(valid=valid,logMonoTime=int(10e9+ms*1e6))
      b=msg.init(key)
      if key=='carState': b.vEgo=6.; b.canValid=True
      if key=='controlsState': b.desiredCurvature=.02
      if key=='longitudinalPlan':b.longitudinalPlanSource=source
      packets.append(list(bytes([len(key)])+key.encode()+msg.to_bytes()))
    page.evaluate('p=>p.forEach(x=>socket.onmessage({data:Uint8Array.from(x).buffer}))',packets)
  check(page.evaluate('document.documentElement.scrollWidth<=innerWidth'),"mobile fit")
  check(not page.is_checked('#turn') and not page.is_checked('#dec') and page.evaluate('opens===0'),"default off")
  page.check('#turn'); page.reload()
  check(page.is_checked('#turn') and not page.is_checked('#dec'),"independent persistence")
  page.check('#dec');page.click('#live');wait('HKG 輔助 · 開啟')
  check('等待資料' in page.inner_text('#t'),'no data')
  emit(0); page.wait_for_timeout(260)
  check('前車 1' in page.inner_text('#c') and '0.02000' in page.inner_text('#t'),'Capnp source and curvature')
  check('不支援' in page.inner_text('#d') and '未確認' in page.inner_text('#l'),'no false eligibility')
  emit(100);page.wait_for_timeout(220)
  check('已記錄 1 筆' in page.inner_text('#count'),'throttle')
  emit(100);wait('資料過期')
  check('資料過期' in page.inner_text('#c'),'repeat does not renew')
  emit(1400,False);wait('資料無效')
  check('資料無效' in page.inner_text('#t'),'invalid')
  emit(1800,True,'cruise');wait('規劃來源 巡航')
  with page.expect_download() as info: page.click('#export')
  data=json.loads(Path(info.value.path()).read_text())
  check(len(data['rows'])==2 and all(set(v)=={'ms','id','source','kph','target_m_inv','stop','driver','fault','dec_available'} for v in data['rows']),'private export allowlist')
  page.evaluate('socket.close()');wait('連線中斷')
  page.wait_for_function('opens===2');wait('已連線')
  check('等待資料' in page.inner_text('#c'),'reconnect clears stale labels')
  emit(3000);wait('前車 1');emit(500);page.wait_for_timeout(280)
  check('已記錄 1 筆' in page.inner_text('#count'),'reboot clears prior clock domain')
  check(page.evaluate("details.url.includes('turn=1&dec=1')"),'independent viewer switches')
  def detail(ms):
    page.evaluate("""ms=>details.onmessage({data:JSON.stringify({format:"i5.observe.v2",tick:10e9+ms*1e6,
      turn:{source:"internal",reason:"shadow",baseline:.02,candidate:.02006,token:"private"},
      curve:{reason:"curve",status:"lower_reference",nav:"route",source:"cruise",pre_raw_kph:66,vturn_kph:77,
             target_now:18,ceiling:19,cruise:21,gps:12345},
      dec:{reason:"veto",gas:.3,actual:.5,hypothetical:0},
      limits:{reason:"bounded",request:8,host:4,candidate:2,panda:null}})})""",ms)
  detail(900);emit(900,source='cruise');wait('候選成立')
  check('0.020060' in page.inner_text('#t') and '68.4' in page.inner_text('#c') and 'route' in page.inner_text('#c'),'real and shadow separation')
  check('假設試算 0.00' in page.inner_text('#d') and '主機 4' in page.inner_text('#l'),'coast and host evidence')
  with page.expect_download() as info: page.click('#export')
  doc=json.loads(Path(info.value.path()).read_text())
  check(doc['format']=='i5.live.v2' and doc['rows'][-1]['observe']['curve']['nav']=='route'
        and not any(k in str(doc) for k in ('gps','private','token','10000000000')),'typed v2 export')
  page.uncheck('#turn')
  check(page.evaluate("details.url.includes('turn=0&dec=1')") and '候選成立' not in page.inner_text('#t'),'turn unsubscribe clears candidate')
  page.check('#turn')
  detail(900);emit(1600);page.wait_for_timeout(260)
  check('候選成立' not in page.inner_text('#t'),'stale overlay hidden')
  page.click('#live')
  check(page.evaluate('details.readyState===3'),'no observer after disconnect')
  page.set_input_files('#file',str(summary));wait('離線合成回放')
  check('704' in page.inner_text('#t') and '否決 4 次' in page.inner_text('#d'),'synthetic summary')
  page.set_input_files('#file',dict(name='bad.json',mimeType='application/json',buffer=b'{"id":"dummy"}'))
  wait('摘要格式錯誤')
  check('dummy' not in page.inner_text('body') and not errors and all(m=='GET' for m,_ in calls),'invalid file rejected and read only')
  browser.close()
