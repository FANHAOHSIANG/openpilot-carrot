import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import vm from 'node:vm';

class Element {
  constructor(tag) { this.tag = tag; this.children = []; this.value = ''; }
  append(...children) { this.children.push(...children); }
  setAttribute(name, value) { this[name] = value; }
  removeAttribute(name) { delete this[name]; }
}
const code = readFileSync(new URL('../src/features/tools/driving_models.js', import.meta.url), 'utf8');
const index = readFileSync(new URL('../index.html', import.meta.url), 'utf8');
const html = readFileSync(new URL('../driving-models.html', import.meta.url), 'utf8');

async function start({missing = false, storage = new Map(), parkPreview = false} = {}) {
  const ids = Object.fromEntries([...html.matchAll(/id="(\w+)"/g)].map(match => [match[1], new Element(match[1])]));
  const progress = new Element('progress');
  const rows = [
    {size:'small', id:'cd210', name:'CD210', source:'carrot-wip'},
    {size:'small', id:'other', name:'Sunny', source:'sunnypilot'},
    {size:'large', id:'n16', name:'N16', source:'carrot-wip'},
    {size:'large', id:'springbok', name:'Springbok', source:'comma.ai', jetlink:true},
    {size:'large', id:'impala', name:'Impala', source:'JetLink', jetlink:true, jetlinkOnly:true}
  ];
  const post = [];
  const endpoints = [];
  const state = {observationOnly:false, offroad:!parkPreview, parkPreview, live:{}, boot:null, job:{},
    next:missing ? {mode:'drive'} : {small:'cd210',large:'n16',primary:'auto',mode:'stock'}};
  const prompts = [];
  const window = {confirm: message => { prompts.push(message); return true; },
    sessionStorage: {getItem: key => storage.get(key), setItem: (key, value) => storage.set(key, value)}};
  const context = vm.createContext({
    window, document: {getElementById: id => ids[id], querySelector: () => progress, createElement: tag => new Element(tag)},
    Option: class { constructor(text, value) { this.text = text; this.value = value; } },
    setTimeout: () => 1, clearTimeout() {}, AbortController,
    fetch: async (url, options) => {
      if (options.method === 'POST') {
        endpoints.push(url);
        post.push(JSON.parse(options.body));
        state.job = {state:'preparing', progress:{phase:'downloading', received:4, total:8, file:'model'}};
        return {ok:true, json:async () => ({ok:true, job:state.job})};
      }
      return {ok:true, json:async () => url.endsWith('/catalog') ? {models:missing ? [] : rows} : structuredClone(state)};
    },
  });
  await vm.runInContext(code, context);
  const update = () => vm.runInContext('refresh()', context);
  const entries = vm.runInContext('fields', context);
  return {entries, ids, state, update, progress, post, endpoints, prompts, window};
}

function chooseMode(ids, value) {
  ids.mode.value = value;
  ids.mode.onchange();
}

test('tools opens a selector outside the eGPU-only dialog', async () => {
  assert.match(index, /id="drivingModelSelector" href="\/driving-models.html"/);
  assert.ok(index.indexOf('drivingModelSelector') < index.indexOf('externalModelLibrary'));
  const {entries, ids} = await start();
  assert.equal(entries.size, 3);
  assert.equal(entries.get('small').select.children.length, 2);
  assert.equal(entries.get('large').select.value, 'n16');
  assert.equal(ids.boot.disabled, true);
  assert.equal(ids.next.disabled, false);
});

test('preserves edits, separates pending and frozen settings, locks writes during transfer and onroad', async () => {
  const {entries, state, update, post, progress, ids} = await start();
  const small = entries.get('small');
  state.boot = {...state.next};
  small.select.value = 'other';
  small.select.onchange();
  await update();
  assert.equal(small.select.value, 'other');
  await small.button.onclick();
  assert.deepEqual(post, [{field:'small',value:'other',expected:state.next}]);
  assert.equal(progress.value, 4);
  assert.equal(entries.get('primary').select.disabled, true);
  state.job = {state:'saved', model:'other'};
  state.next.small = 'other';
  await update();
  assert.equal(small.boot.textContent, 'CD210');
  assert.equal(small.next.textContent, 'Sunny');
  state.offroad = false;
  await update();
  assert.ok(small.select.disabled && ids.boot.disabled && ids.next.disabled);
  await ids.next.onclick();
  assert.equal(post.length, 1);
});

test('probe reports fallback by the model actually tested', async () => {
  const {state, update, post, ids} = await start();
  await ids.next.onclick();
  assert.deepEqual(post, [{field:'probe',value:'next'}]);
  state.job = {state:'observed',model:'next',result:{passed:true, id:'cd210', ms:[1,2,3],
    failures:[{id:'n16',error:'TimeoutError'}], usb:true}};
  await update();
  assert.match(ids.result.textContent, /N16 試跑失敗.*實際通過「CD210」/);
});

test('can repair a missing default or saved file, without changing model or priority', async () => {
  const {entries, state, update, post, ids} = await start();
  const large = entries.get('large');
  const small = entries.get('small');
  assert.ok(small.button.disabled && entries.get('primary').button.disabled);
  assert.equal(large.button.disabled, false);
  assert.equal(large.button.textContent, '驗證與修復');
  await ids.boot.onclick();
  await large.button.onclick();
  await ids.next.onclick();
  assert.deepEqual(post, [{field:'large', value:'n16', expected:state.next}]);
  assert.ok(large.button.disabled && ids.next.disabled);
  state.job = {state:'failed', reason:'ValueError'};
  state.next.small = 'other';
  await update();
  assert.equal(small.button.textContent, '驗證與修復');
  assert.equal(small.button.disabled, false);
  await small.button.onclick();
  assert.deepEqual(post[1], {field:'small', value:'other', expected:state.next});
});

test('stale or incompatible status cannot leave actions enabled or progress visible', async () => {
  const {entries, state, update, post, ids, progress} = await start();
  const large = entries.get('large');
  for (const invalid of [{observationOnly:true}, {offroad:'false'}, {job:{state:'unknown'}}, {next:null},
    {next:{...state.next, mode:'invalid'}}, {next:{...state.next, small:'n16'}}, {boot:{}},
    {live:null}, {live:{state:'unknown'}}, {live:{state:'running',id:'cd210'}}]) {
    const previous = {...state};
    Object.assign(state, invalid);
    await update();
    assert.ok(large.select.disabled && large.button.disabled && ids.next.disabled && ids.boot.disabled);
    assert.ok(ids.drive.disabled && ids.mode.disabled && progress.hidden);
    assert.equal(ids.job.textContent, '');
    await large.button.onclick();
    await ids.next.onclick();
    assert.deepEqual(post, []);
    Object.assign(state, previous);
    await update();
    assert.equal(large.button.disabled, false);
  }
  await large.button.onclick();
  assert.equal(progress.hidden, false);
  state.observationOnly = true;
  await update();
  assert.ok(progress.hidden && large.button.disabled);
});

test('activation confirms the saved profile, rejects unsaved or onroad actions and preserves the boot state', async () => {
  const {ids, entries, state, update, post, prompts, window} = await start();
  assert.ok(ids.drive.disabled && !ids.mode.disabled);
  chooseMode(ids, 'drive');
  assert.ok(!ids.drive.disabled);
  const small = entries.get('small');
  small.select.value = 'other';
  small.select.onchange();
  assert.ok(ids.drive.disabled && ids.next.disabled);
  await ids.drive.onclick();
  assert.equal(prompts.length, 0);
  small.select.value = 'cd210';
  small.select.onchange();
  state.offroad = false;
  await update();
  await ids.drive.onclick();
  assert.equal(prompts.length, 0);
  state.offroad = true;
  state.boot = {...state.next};
  await update();
  const confirm = window.confirm;
  window.confirm = () => false;
  await ids.drive.onclick();
  assert.equal(post.length, 0);
  window.confirm = confirm;
  await ids.drive.onclick();
  assert.match(prompts[0], /開機.*實車.*轉向.*車速/);
  assert.match(prompts[0], /CD210.*N16.*外接 GPU/);
  assert.deepEqual(post, [{field:'mode',value:'drive',expected:state.next,confirmDrive:true}]);
  assert.ok(ids.drive.disabled && ids.mode.disabled);
  state.next.mode = 'drive';
  state.job = {state:'saved',model:'drive'};
  await update();
  assert.match(ids.current.textContent, /Carrot/);
  assert.match(ids.planned.textContent, /所選模型/);
  assert.match(ids.live.textContent, /沒有 modeld 回報/);
  assert.ok(ids.drive.disabled && !ids.mode.disabled);
  small.select.value = 'other';
  small.select.onchange();
  await small.button.onclick();
  assert.match(prompts[1], /Sunny/);
  assert.deepEqual(post[1], {field:'small',value:'other',confirmDrive:true,expected:state.next});
});

test('live inference and fallbacks stay distinct from synthetic tests and next-boot rollback', async () => {
  const {ids, state, post, update} = await start();
  state.next.mode = 'drive';
  state.boot = {...state.next};
  state.live = {state:'running',id:'n16',reason:''};
  await update();
  assert.match(ids.live.textContent, /使用中.*N16/);
  state.live = {state:'fallback',id:'cd210',reason:'USB'};
  state.job = {state:'observed',model:'next',result:{passed:true,id:'other',ms:[1,2,3],failures:[],usb:true}};
  await update();
  assert.match(ids.live.textContent, /已回退.*CD210.*USB/);
  assert.match(ids.result.textContent, /Sunny/);
  assert.doesNotMatch(ids.live.textContent, /Sunny/);
  chooseMode(ids, 'stock');
  await ids.drive.onclick();
  assert.deepEqual(post, [{field:'mode',value:'stock',expected:state.next}]);
});

test('a missing optional catalog only allows restoring Carrot when parked', async () => {
  const {ids, entries, state, post, update} = await start({missing:true});
  assert.equal(entries.size, 0);
  assert.ok(ids.drive.disabled && ids.next.disabled && ids.boot.disabled && !ids.mode.disabled);
  chooseMode(ids, 'stock');
  state.offroad = false;
  await update();
  await ids.drive.onclick();
  assert.equal(post.length, 0);
  state.offroad = true;
  await update();
  await ids.drive.onclick();
  assert.deepEqual(post, [{field:'mode',value:'stock',expected:{mode:'drive'}}]);
});

test('park preview persists only a tab draft and never sends a selection or probe', async () => {
  const storage = new Map();
  const first = await start({storage, parkPreview:true});
  const {entries, ids, post, state} = first;
  const small = entries.get('small');
  assert.equal(small.select.disabled, false);
  assert.ok(small.button.disabled && ids.drive.disabled && ids.next.disabled);
  small.select.value = 'other';
  small.select.onchange();
  await small.button.onclick();
  await ids.next.onclick();
  await ids.drive.onclick();
  assert.deepEqual(post, []);
  assert.equal(state.next.small, 'cd210');
  const next = await start({storage, parkPreview:true});
  assert.equal(next.entries.get('small').select.value, 'other');
  assert.equal(next.entries.get('small').select.disabled, false);
  next.state.parkPreview = false;
  await next.update();
  assert.equal(next.entries.get('small').select.disabled, true);
  next.state.offroad = true;
  await next.update();
  assert.equal(next.entries.get('small').select.value, 'other');
  assert.match(next.ids.notice.textContent, /不會自動套用/);
  assert.deepEqual(next.post, []);
  await next.entries.get('small').button.onclick();
  assert.deepEqual(next.post, [{field:'small', value:'other', expected:next.state.next}]);
});


test('stationary Park saves the complete profile in one tap without downloading or activating this boot', async () => {
  const {entries, ids, state, update, post, endpoints, prompts} = await start({parkPreview:true});
  state.boot = {...state.next};
  state.parkSave = true;
  await update();
  chooseMode(ids, 'drive');
  assert.match(html, /id="drive" disabled>儲存供下次開機套用/);
  assert.ok(!ids.drive.disabled && ids.next.disabled && entries.get('small').button.disabled);
  entries.get('small').select.value = 'other';
  entries.get('small').select.onchange();
  entries.get('primary').select.value = 'internal';
  entries.get('primary').select.onchange();
  assert.deepEqual(post, []);
  await ids.drive.onclick();
  assert.deepEqual(endpoints, ['/api/driving-models/park-selection']);
  assert.deepEqual(post, [{selection:{small:'other',large:'n16',primary:'internal'}, expected:state.next, confirmDrive:true}]);
  assert.deepEqual(prompts, []);
  assert.ok(ids.drive.disabled);
  state.next = {...post[0].selection,mode:'drive'};
  state.job = {state:'saved',model:'drive',parkSave:true};
  await update();
  assert.match(ids.job.textContent, /已儲存.*下次完整開機.*本次模型未變更/);
  assert.match(ids.current.textContent, /Carrot/);
  assert.ok(ids.drive.disabled);
  state.parkSave = state.parkPreview = false;
  await update();
  await ids.drive.onclick();
  assert.equal(post.length, 1);
});


test('Park save rejects invalid pairings and accepts a JetLink-only ONNX after selecting JetLink', async () => {
  const {entries, ids, state, update, post} = await start({parkPreview:true});
  state.boot = {...state.next};
  state.parkSave = true;
  await update();
  chooseMode(ids, 'drive');
  const large = entries.get('large').select;
  const primary = entries.get('primary').select;
  large.value = 'impala';
  large.onchange();
  assert.match(ids.transportHint.textContent, /只支援 JetLink/);
  assert.ok(ids.drive.disabled);
  await ids.drive.onclick();
  assert.equal(post.length, 0);
  primary.value = 'jetlink';
  primary.onchange();
  assert.ok(!ids.drive.disabled);
  assert.equal(ids.transportHint.textContent, '');
  await ids.drive.onclick();
  assert.deepEqual(post[0].selection, {small:'cd210',large:'impala',primary:'jetlink'});
});

test('the same Park button stages Carrot original mode and ignores unsaved model edits', async () => {
  const {ids, entries, state, update, post, endpoints} = await start({parkPreview:true});
  state.next.mode = 'drive';
  state.boot = {...state.next};
  state.parkSave = true;
  await update();
  assert.ok(ids.drive.disabled);
  const large = entries.get('large').select;
  large.value = 'impala';
  large.onchange();
  chooseMode(ids, 'stock');
  await ids.drive.onclick();
  assert.deepEqual(endpoints, ['/api/driving-models/park-selection']);
  assert.deepEqual(post, [{mode:'stock', expected:state.next, confirmDrive:true}]);
  state.next.mode = 'stock';
  state.job = {state:'saved',model:'stock',parkSave:true};
  await update();
  assert.match(ids.planned.textContent, /Carrot 原設定/);
  assert.match(ids.current.textContent, /所選模型/);
  assert.ok(ids.drive.disabled);
});
