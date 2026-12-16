const $ = id => document.getElementById(id);
const root = '/api/driving-models/';
const fields = new Map();
const names = new Map([['auto', '優先外接 GPU'], ['internal', '只用內建 GPU']]);
const label = key => names.get(key) || key || '尚無開機紀錄';
const text = (tag, value) => Object.assign(document.createElement(tag), {textContent: value});
const progress = document.querySelector('progress');
let pending = false;
let timer;
let state;
let seq = 0;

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
    groups.get(model.source).append(new Option(model.name + (model.shared ? ' · 共用權重' : ''), model.id));
  }
  const button = text('button', '儲存');
  button.onclick = () => submit(field, select.value);
  const entry = {select, button, title, dirty: false};
  select.onchange = () => { entry.dirty = true; locks(); };
  row.append(select, button);
  const readout = document.createElement('div');
  readout.className = 'readout';
  for (const [key, caption] of [['boot','本次開機'], ['next','下次開機']]) {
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

function locks() {
  const disabled = locked();
  for (const [field, entry] of fields) {
    const same = entry.select.value === state?.next[field];
    // Selected files can be missing after a cache cleanup, including the default N16.
    const repair = same && field !== 'primary' && entry.select.value !== 'cd210';
    entry.button.textContent = repair ? '驗證與修復' : '儲存';
    entry.button.setAttribute('aria-label', entry.button.textContent + entry.title);
    entry.select.disabled = disabled;
    entry.button.disabled = disabled || !entry.select.value || (same && !repair);
  }
  $('next').disabled = disabled;
  $('boot').disabled = disabled || !state?.boot;
}

function disconnected(message) {
  state = null;
  locks();
  progress.hidden = true;
  $('job').textContent = '';
  $('result').textContent = '';
  $('notice').textContent = message;
}

function render(data) {
  state = data;
  const job = data.job;
  for (const [field, entry] of fields) {
    entry.boot.textContent = label(data.boot?.[field]);
    entry.next.textContent = label(data.next[field]);
    if (!entry.dirty || entry.select.value === data.next[field]) {
      entry.select.value = data.next[field];
      entry.dirty = false;
    }
  }
  $('notice').textContent = data.offroad ? '裝置處於停駛模式。操作前請確認已停妥並關閉點火。' :
    '目前僅供瀏覽。請關閉點火，等裝置進入停駛狀態。強制停駛時不可變更。';
  progress.hidden = true;
  const p = job.progress;
  const phases = {connecting:'連線中', downloading:'下載中', verifying:'驗證中', installing:'安裝中', probing:'試跑中'};
  $('result').textContent = '';
  if (job.state === 'preparing') {
    $('job').textContent = p ? (phases[p.phase] || '準備中') + ' · ' + label(p.file) : '準備中…';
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
    $('job').textContent = '操作未完成，保留上次設定。' + (job.reason === 'offroad' ? '停駛狀態已改變。' :
      job.reason === 'IgnitionUnavailable' ? '無法確認點火已關閉，請檢查裝置連線與點火狀態。' :
      '請檢查網路、儲存空間與硬體。' + (job.reason || ''));
  } else if (job.state === 'saved') {
    $('job').textContent = '已儲存「' + label(job.model) + '」，下次開機套用於觀察。';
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

async function refresh() {
  clearTimeout(timer);
  const id = ++seq;
  try {
    if (!fields.size) {
      const {models} = await request('catalog');
      if (id !== seq) return;
      if (!Array.isArray(models) || !models.some(m => m.size === 'small') || !models.some(m => m.size === 'large')) {
        throw new Error('incomplete catalog');
      }
      for (const item of models) {
        item.shared = item.sha256 && models.some(other => other.id !== item.id && item.sha256 === other.sha256);
      }
      const small = models.filter(m => m.size === 'small');
      const large = models.filter(m => m.size === 'large');
      build('small', '小模型 · 內建 GPU', small.length + ' 個選項。外接模型無法試跑時，先試此選擇，再回退到 CD210。', small);
      build('large', '大模型 · USB GPU', large.length + ' 個選項。需要相容的外接 GPU。未連接也可以瀏覽。', large);
      build('primary', '試跑優先順序', '切換順序不會清除另一組選擇。', ['auto','internal'].map(id => ({id, name: label(id), source:'優先順序'})));
      locks();
    }
    const data = await request('status');
    if (id !== seq) return;
    if (data?.observationOnly !== true || typeof data.offroad !== 'boolean' || !data.job ||
        ![undefined, 'preparing', 'saved', 'failed', 'observed'].includes(data.job.state) ||
        [...fields.keys()].some(key => typeof data.next?.[key] !== 'string')) {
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
  if (locked() || (field === 'probe' && value === 'boot' && !state.boot)) return;
  ++seq;
  clearTimeout(timer);
  pending = true;
  locks();
  try {
    const reply = await request('selection', {method:'POST', headers:{'Content-Type':'application/json'},
      body:JSON.stringify({field, value})});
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
for (const which of ['boot','next']) $(which).onclick = () => submit('probe', which);
refresh();
