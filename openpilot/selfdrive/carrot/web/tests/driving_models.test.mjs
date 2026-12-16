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

async function start() {
  const ids = Object.fromEntries([...html.matchAll(/id="(\w+)"/g)].map(match => [match[1], new Element(match[1])]));
  const progress = new Element('progress');
  const rows = [
    {size:'small', id:'cd210', name:'CD210', source:'carrot-wip'},
    {size:'small', id:'other', name:'Sunny', source:'sunnypilot'},
    {size:'large', id:'n16', name:'N16', source:'carrot-wip'}
  ];
  const post = [];
  const state = {observationOnly:true, offroad:true, next:{small:'cd210',large:'n16',primary:'auto'}, boot:null, job:{}};
  const context = vm.createContext({
    document: {getElementById: id => ids[id], querySelector: () => progress, createElement: tag => new Element(tag)},
    Option: class { constructor(text, value) { this.text = text; this.value = value; } },
    setTimeout: () => 1, clearTimeout() {}, AbortController,
    fetch: async (url, options) => {
      if (options.method === 'POST') {
        post.push(JSON.parse(options.body));
        state.job = {state:'preparing', progress:{phase:'downloading', received:4, total:8, file:'model'}};
        return {ok:true, json:async () => ({ok:true, job:state.job})};
      }
      return {ok:true, json:async () => url.endsWith('/catalog') ? {models:rows} : state};
    },
  });
  await vm.runInContext(code, context);
  const update = () => vm.runInContext('refresh()', context);
  const entries = vm.runInContext('fields', context);
  return {entries, ids, state, update, progress, post};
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
  assert.deepEqual(post, [{field:'small',value:'other'}]);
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
  assert.deepEqual(post, [{field:'large', value:'n16'}]);
  assert.ok(large.button.disabled && ids.next.disabled);
  state.job = {state:'failed', reason:'ValueError'};
  state.next.small = 'other';
  await update();
  assert.equal(small.button.textContent, '驗證與修復');
  assert.equal(small.button.disabled, false);
  await small.button.onclick();
  assert.deepEqual(post[1], {field:'small', value:'other'});
});

test('stale or incompatible status cannot leave actions enabled or progress visible', async () => {
  const {entries, state, update, post, ids, progress} = await start();
  const large = entries.get('large');
  for (const invalid of [{observationOnly:false}, {offroad:'false'}, {job:{state:'unknown'}}, {next:null}]) {
    const previous = {...state};
    Object.assign(state, invalid);
    await update();
    assert.ok(large.select.disabled && large.button.disabled && ids.next.disabled && ids.boot.disabled);
    assert.ok(progress.hidden);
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
  state.observationOnly = false;
  await update();
  assert.ok(progress.hidden && large.button.disabled);
});
