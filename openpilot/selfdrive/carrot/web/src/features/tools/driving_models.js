const $ = id => document.getElementById(id);
const root = '/api/driving-models/';
const fields = new Map();
const jetlinkInfo = new Map();
const names = new Map([['auto', '優先外接 GPU'], ['internal', '只用內建 GPU'], ['jetlink', 'JetLink']]);
const modes = new Map([['stock', 'Carrot 原設定'], ['drive', '所選模型']]);
const label = key => names.get(key) || key || '尚無開機紀錄';
const text = (tag, value) => Object.assign(document.createElement(tag), {textContent: value});
const progress = document.querySelector('progress');
let pending = false;
let timer;
let state;
let modeChoice;
let seq = 0;
const draftKey = 'carrot.driving-models.park-preview.v1';
const draft = {};
try {
  const saved = JSON.parse(window.sessionStorage.getItem(draftKey) || '{}');
  for (const key of ['small', 'large', 'primary']) {
    if (typeof saved?.[key] === 'string') draft[key] = saved[key];
  }
} catch { /* The current tab still holds choices if storage is unavailable. */ }

function saveDraft() {
  try { window.sessionStorage.setItem(draftKey, JSON.stringify(draft)); } catch { /* optional */ }
}

function previewOnly() {
  return !pending && state?.offroad === false && state.parkPreview === true && state.job.state !== 'preparing';
}

$('back').onclick = event => {
  if (document.referrer && new URL(document.referrer).origin === location.origin && history.length > 1) {
    event.preventDefault();
    history.back();
  }
};

function build(field, title, hint, rows) {
  const card = document.createElement('section');
  const row = document.createElement('div');
  row.className = 'row';
  const select = document.createElement('select');
  select.id = field;
  select.setAttribute('aria-label', title);
  const groups = new Map();
  for (const model of rows) {
    if (!groups.has(model.source)) {
      const group = document.createElement('optgroup');
      group.label = model.source;
      groups.set(model.source, group);
      select.append(group);
    }
    names.set(model.id, model.name);
    if (field === 'large') jetlinkInfo.set(model.id, model);
    const option = new Option(model.name + (model.shared ? ' · 共用權重' : ''), model.id);
    groups.get(model.source).append(option);
    if (field === 'large') model.option = option;
  }
  const button = text('button', '儲存');
  button.onclick = () => submit(field, select.value);
  const entry = {select, button, title, options: new Set(rows.map(row => row.id)), dirty: false};
  select.onchange = () => {
    if (entry.options.has(select.value) && (previewOnly() || (state?.offroad && draft[field]))) {
      if (select.value === state.next[field]) delete draft[field];
      else draft[field] = select.value;
      saveDraft();
    }
    entry.dirty = true;
    locks();
  };
  row.append(select, button);
  const readout = document.createElement('div');
  readout.className = 'readout';
  for (const [key, caption] of [['boot','開機紀錄'], ['next','已儲存']]) {
    const line = document.createElement('div');
    entry[key] = text('b', '—');
    line.append(text('span', caption), entry[key]);
    readout.append(line);
  }
  card.append(text('h2', title), text('p', hint), row, readout);
  fields.set(field, entry);
  $('fields').append(card);
}

function locked() {
  return pending || state?.offroad !== true || state.job.state === 'preparing';
}

function compatibleLarge() {
  if (!jetlinkInfo.size) return true;
  const picked = jetlinkInfo.get(fields.get('large')?.select.value);
  const transport = fields.get('primary')?.select.value;
  return !!picked && (transport === 'jetlink' ? picked.jetlink === true : (transport !== 'auto' || picked.jetlinkOnly !== true));
}

function parkSaveReady() {
  if (!previewOnly() || state.parkSave !== true || state.boot === null || fields.size !== 3) return false;
  if (modeChoice === 'stock') return state.next.mode === 'drive';
  return modeChoice === 'drive' && compatibleLarge() && (state.next.mode !== 'drive' || dirty()) &&
    [...fields].every(([, entry]) => entry.options.has(entry.select.value));
}

function dirty() {
  return [...fields].some(([field, entry]) => entry.select.value !== state.next[field]);
}

function locks() {
  const disabled = locked() || !fields.size;
  const transport = fields.get('primary')?.select.value;
  for (const {option, jetlink, jetlinkOnly} of jetlinkInfo.values()) {
    option.disabled = transport === 'jetlink' ? jetlink !== true : transport === 'auto' && jetlinkOnly === true;
  }
  for (const [field, entry] of fields) {
    const same = entry.select.value === state?.next[field];
    // Selected files can be missing after a cache cleanup, including the default N16.
    const repair = same && field !== 'primary' && entry.select.value !== 'cd210';
    entry.button.textContent = repair ? '驗證與修復' : '儲存';
    entry.button.setAttribute('aria-label', entry.button.textContent + entry.title);
    entry.select.disabled = disabled && !previewOnly();
    entry.button.disabled = disabled || !entry.select.value || (same && !repair);
  }
  $('next').disabled = disabled || dirty();
  $('boot').disabled = disabled || !state?.boot;
  $('mode').disabled = locked() && !previewOnly();
  $('drive').disabled = state?.parkPreview ? !parkSaveReady() :
    (locked() || !modes.has(modeChoice) || modeChoice === state.next.mode ||
      (modeChoice === 'drive' && (!fields.size || dirty() || !compatibleLarge())));
  $('transportHint').textContent = !state || compatibleLarge() ? '' :
    (transport === 'jetlink' ? '請選擇支援 JetLink 的大模型。' : '這款大模型只支援 JetLink，不能用於 USB GPU。');
}

function disconnected(message) {
  state = null;
  locks();
  progress.hidden = true;
  $('job').textContent = '';
  $('result').textContent = '';
  $('notice').textContent = message;
  for (const id of ['live', 'current', 'planned', 'summary']) $(id).textContent = '—';
}

function describe(selection) {
  return '小模型「' + label(selection.small) + '」、大模型「' + label(selection.large) + '」，' + label(selection.primary);
}

function liveLabel(live) {
  if (!live.state) return '目前沒有 modeld 回報';
  const status = {running:'使用中', fallback:'已回退', loading:'載入中'}[live.state];
  const model = live.id ? ' · ' + label(live.id) : '';
  return status + model + (live.reason ? '（' + live.reason + '）' : '');
}

function render(data) {
  const previousMode = state?.next.mode;
  state = data;
  if (modeChoice === undefined || (previousMode !== undefined && previousMode !== data.next.mode)) modeChoice = undefined;
  // While parked, the initial save target is the current pending choice. An
  // explicit mode edit stays local until the one confirmation button is used.
  modeChoice ??= data.next.mode;
  $('mode').value = modeChoice;
  const job = data.job;
  $('live').textContent = liveLabel(data.live);
  $('current').textContent = modes.get(data.boot?.mode) || '尚無開機紀錄';
  $('planned').textContent = modes.get(data.next.mode);
  $('summary').textContent = !fields.size ? '無法載入模型清單。已啟用時仍可恢復原設定。' :
    describe(data.next) + (data.next.mode === 'drive' ? '。已啟用，儲存後請重新開機。' : '。尚未啟用。');
  for (const [field, entry] of fields) {
    entry.boot.textContent = label(data.boot?.[field]);
    entry.next.textContent = label(data.next[field]);
    if (draft[field] && (draft[field] === data.next[field] || !entry.options.has(draft[field]))) {
      delete draft[field];
      saveDraft();
    }
    if (!entry.dirty || entry.select.value === data.next[field]) {
      entry.select.value = draft[field] || data.next[field];
      entry.dirty = entry.select.value !== data.next[field];
    }
  }
  const hasDraft = Object.keys(draft).length > 0;
  $('notice').textContent = data.offroad ?
    (hasDraft ? '已帶入先前的預選。請核對並按「儲存」；預選不會自動套用。' : '變更前請確認已停妥並關閉點火。行車中不會切換模型。') :
    data.parkSave === true ? '車輛已停穩並排入 P 檔。選好後按一次「儲存供下次開機套用」。請等到顯示已儲存才熄火。' :
    data.parkPreview === true ? '可先預選。車機尚未確認本次開機設定，暫時不能儲存。' :
    '目前僅供瀏覽。請關閉點火，等裝置進入停駛狀態。';
  if (data.parkPreview) {
    $('summary').textContent = '可選 Carrot 原設定或所選模型。只在下次完整開機套用，本次推論不變。';
  }
  progress.hidden = true;
  const p = job.progress;
  const phases = {connecting:'連線中', downloading:'下載中', verifying:'驗證中', installing:'安裝中', probing:'試跑中'};
  $('result').textContent = '';
  if (job.state === 'preparing') {
    $('job').textContent = job.parkSave ? '正在確認模型檔案並儲存，請保持 P 檔且不要熄火。' : p ? (phases[p.phase] || '準備中') + ' · ' + label(p.file) : '準備中…';
    progress.hidden = false;
    if (p?.total) {
      progress.max = p.total;
      progress.value = p.received;
      $('job').textContent += ' · ' + Math.floor(100*p.received/p.total) + '%';
    } else {
      progress.removeAttribute('value');
      if (p?.received) $('job').textContent += ' · ' + (p.received/1048576).toFixed(1) + ' MiB';
    }
  } else if (job.state === 'failed') {
    $('job').textContent = job.parkSave ?
      (job.reason === 'park_changed' ? '未儲存：車輛已不符合 P 檔停車條件。' :
        job.reason === 'ModelNotPrepared' ? '未儲存：模型檔案缺少或未通過驗證，請先完成模型準備。' :
        '未確認儲存完成。請核對「已儲存」欄位，再決定是否重試。') :
      '操作未完成，保留上次設定。' + (job.reason === 'offroad' ? '停駛狀態已改變。' :
      job.reason === 'IgnitionUnavailable' ? '無法確認點火已關閉，請檢查裝置連線與點火狀態。' :
      '請檢查網路、儲存空間與硬體。' + (job.reason || ''));
  } else if (job.state === 'saved') {
    $('job').textContent = job.parkSave ? '已儲存，下次完整開機套用。本次模型未變更。' : '已儲存「' + (modes.get(job.model) || label(job.model)) + '」。' +
      (data.next.mode === 'drive' ? '請重新開機套用行車設定。' : job.model === 'stock' ? '重新開機後恢復原設定。' : '啟用後才會用於行車。');
  } else if (job.state === 'observed') {
    const r = job.result;
    const info = [];
    if (!r.usb) info.push('未偵測到可用的 USB GPU');
    for (const fail of r.failures) info.push(label(fail.id) + ' 試跑失敗 (' + fail.error + ')');
    info.push(r.passed ? '實際通過「' + label(r.id) + '」 · ' + r.ms.join(' / ') + ' ms' : '沒有模型通過本次試跑。');
    $('job').textContent = job.model === 'next' ? '已儲存設定的試跑結果' : '本次開機設定的試跑結果';
    $('result').textContent = info.join('。');
  } else {
    $('job').textContent = '';
  }
  locks();
}

async function request(path, options = {}) {
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), 10000);
  try {
    const response = await fetch(root + path, {...options, cache:'no-store', signal:controller.signal});
    if (!response.ok) throw new Error('unavailable');
    return await response.json();
  } finally {
    clearTimeout(timeout);
  }
}

function validProfile(profile) {
  if (!modes.has(profile?.mode)) return false;
  if (!fields.size && Object.keys(profile).length === 1) return true;
  return ['small', 'large', 'primary'].every(key => typeof profile[key] === 'string' && profile[key] &&
    (!fields.size || fields.get(key).options.has(profile[key])));
}

function validLive(live) {
  return live && typeof live === 'object' && !Array.isArray(live) &&
    (!Object.keys(live).length || (['running','fallback','loading'].includes(live.state) &&
      typeof live.id === 'string' && typeof live.reason === 'string'));
}

async function refresh() {
  clearTimeout(timer);
  const id = ++seq;
  try {
    if (!fields.size) {
      const {models, jetlinkUnavailable = []} = await request('catalog');
      if (id !== seq) return;
      if (!Array.isArray(models)) throw new Error('invalid catalog');
      if (models.length) {
        const small = models.filter(m => m.size === 'small');
        const large = models.filter(m => m.size === 'large');
        if (!small.length || !large.length) throw new Error('incomplete catalog');
        for (const item of models) {
          item.shared = item.sha256 && models.some(other => other.id !== item.id && item.sha256 === other.sha256);
        }
        build('small', '小模型 · 內建 GPU', small.length + ' 個選項。外接模型無法使用時，優先使用此模型。', small);
        build('large', '大模型 · 外接推論', large.filter(row => row.jetlink).length + ' 款 JetLink 模型。須在 App 準備同一模型。' +
          (jetlinkUnavailable.length ? '另有 ' + jetlinkUnavailable.length + ' 款未通過相容性驗證，暫不開放。' : ''), large);
        build('primary', '行車優先順序', '切換順序不會清除另一組選擇。', ['auto','internal','jetlink'].map(id => ({id, name: label(id), source:'優先順序'})));
        locks();
      }
    }
    const data = await request('status');
    if (id !== seq) return;
    if (data?.observationOnly !== false || typeof data.offroad !== 'boolean' ||
        (data.parkPreview !== undefined && typeof data.parkPreview !== 'boolean') ||
        (data.parkSave !== undefined && typeof data.parkSave !== 'boolean') ||
        (data.parkSave === true && (data.parkPreview !== true || data.boot === null)) ||
        (data.parkPreview === true && data.offroad) || !validLive(data.live) ||
        !data.job || typeof data.job !== 'object' || Array.isArray(data.job) ||
        ![undefined, 'preparing', 'saved', 'failed', 'observed'].includes(data.job.state) ||
        !validProfile(data.next) || (data.boot !== null && !validProfile(data.boot))) {
      throw new Error('incompatible status');
    }
    render(data);
  } catch {
    if (id !== seq) return;
    disconnected('無法確認裝置狀態，暫停操作。正在重新連線…');
  } finally {
    if (id === seq) timer = setTimeout(refresh, state?.job.state === 'preparing' ? 650 : 2500);
  }
}

async function submit(field, value) {
  if (locked() || (field === 'mode' ? $('drive').disabled : field === 'probe' ? $(value).disabled : fields.get(field).button.disabled)) return;
  const body = {field, value};
  if (field !== 'probe') {
    body.expected = {...state.next};
    if (field === 'mode' && value === 'stock') {
      if (!window.confirm('確定下次開機恢復 Carrot 原行車設定？本次行車模型不變。')) return;
    } else if (field === 'mode' || state.next.mode === 'drive') {
      const selection = field === 'mode' ? state.next : {...state.next, [field]:value};
      if (!window.confirm('下次開機將使用下列設定進行實車推論，可能影響轉向與車速控制。\n' +
          describe(selection) + '。\n請確認已停妥並關閉點火。確定儲存並於重新開機後套用？')) return;
      body.confirmDrive = true;
    }
  }
  await sendSelection('selection', body);
}

async function saveForNextBoot() {
  if (!parkSaveReady() || $('drive').disabled) return;
  const selection = modeChoice === 'stock' ? {mode:'stock'} :
    {selection:Object.fromEntries([...fields].map(([name, entry]) => [name, entry.select.value]))};
  await sendSelection('park-selection', {...selection, expected:{...state.next}, confirmDrive:true});
}

async function sendSelection(path, body) {
  ++seq;
  clearTimeout(timer);
  pending = true;
  locks();
  try {
    const reply = await request(path, {method:'POST', headers:{'Content-Type':'application/json'},
      body:JSON.stringify(body)});
    if (reply?.ok !== true) throw new Error('rejected');
    await refresh();
  } catch {
    disconnected('無法確認操作，請等待狀態更新。');
    timer = setTimeout(refresh, 2500);
  } finally {
    pending = false;
    locks();
  }
}
$('mode').onchange = () => {
  if ($('mode').disabled) return;
  modeChoice = $('mode').value;
  locks();
};
$('drive').onclick = () => state?.parkPreview ? saveForNextBoot() : submit('mode', modeChoice);
for (const which of ['boot','next']) $(which).onclick = () => submit('probe', which);
refresh();
