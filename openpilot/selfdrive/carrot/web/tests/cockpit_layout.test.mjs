import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import vm from 'node:vm';

const css=readFileSync(new URL('../css/cockpit.css',import.meta.url),'utf8');
test('viewport has a definite percentage and vh fallback when dvh is unsupported',()=>{
  const legacy=css.replace(/[^{};]+:[^{};]*dvh[^{};]*;?/g,'');
  assert.match(legacy,/html\{height:100%;overflow:hidden\}/);
  assert.match(legacy,/body\{[^}]*height:100%;height:100vh;min-height:0;/);
  assert.match(legacy,/grid-template-rows:calc\(var\(--status-size\)[^;]+minmax\(0,1fr\)[^;]+var\(--dock-size\)/);
});
