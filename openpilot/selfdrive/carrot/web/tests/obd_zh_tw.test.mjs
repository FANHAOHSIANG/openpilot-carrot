import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import vm from "node:vm";

const read = (relative) => readFileSync(new URL(relative, import.meta.url), "utf8");
const source = read("../js/pages/obd_diag.js");
const pack = (lang) => {
  let strings;
  vm.runInNewContext(read(`../js/translations/${lang}.js`), {
    window: { CarrotTranslations: { register(_, translations) { strings = translations.strings; } } },
  });
  return strings;
};
const wait = () => new Promise((resolve) => setImmediate(resolve));

class FakeNode {
  constructor(tag) { this.tag = tag; this.dataset = {}; this.children = []; this.attributes = {}; this.style = {}; }
  set textContent(value) { this.text = String(value); this.children = []; }
  get textContent() { return (this.text ?? "") + this.children.map((child) => child.textContent).join(" "); }
  get childElementCount() { return this.children.length; }
  get lastChild() { return this.children.at(-1); }
  append(...nodes) { this.children.push(...nodes); }
  prepend(...nodes) { this.children.unshift(...nodes); }
  replaceChildren(...nodes) { this.children = nodes; this.text = ""; }
  setAttribute(name, value) { this.attributes[name] = value; }
  addEventListener() {}
  showModal() { this.open = true; }
  querySelectorAll(selector) {
    const attr = selector.match(/^\[data-(\w+)(?:=([^\]]+))?\]$/);
    const match = attr ? (n) => Object.hasOwn(n.dataset, attr[1]) && (attr[2] === undefined || n.dataset[attr[1]] === attr[2].replaceAll('"', ""))
      : (n) => n.tag === selector;
    return this.children.flatMap((node) => [...(match(node) ? [node] : []), ...node.querySelectorAll(selector)]);
  }
  querySelector(selector) { return this.querySelectorAll(selector)[0] ?? null; }
}
function harness(lang, snapshot) {
  const strings = pack(lang);
  const shortcut = new FakeNode("button"), body = new FakeNode("body");
  const document = { readyState: "complete", getElementById: () => shortcut, createElement: (tag) => new FakeNode(tag), body };
  const requests = [];
  vm.runInNewContext(source, {
    document, window: { addEventListener() {} }, Node: FakeNode, getUIText: (key, fallback) => strings[key] ?? fallback,
    setTimeout() {}, clearTimeout() {}, fetch(url, options) {
      requests.push([url, options?.method ?? "GET"]);
      const data = url === "/api/obd/request" ? {
        ok: true, decoded: { dtcs: [{ code: "P1000", ftb: "01", status: "09", flags: ["지금 고장", "확정"] }] },
      } : snapshot;
      return Promise.resolve({ ok: true, json: async () => data });
    },
  });
  shortcut.onclick();
  return { shortcut, dialog: body.lastChild, requests };
}
test("Carrot Tools opens Traditional Chinese OBD tabs and setup status without diagnostic writes", async () => {
  const ui = harness("zh", { enabled: false, onroad: false, running: false });
  await wait();
  assert.equal(ui.shortcut.textContent, "OBD 診斷器（試驗中）");
  assert.equal(ui.dialog.attributes["aria-label"], "OBD 診斷器（試驗中）");
  assert.deepEqual(ui.dialog.querySelectorAll("[data-tab]").map((n) => n.textContent),
    ["即時數據", "電池單體", "ECU 資料", "標準 OBD", "故障碼", "模組資訊", "連線狀態"]);
  assert.match(ui.dialog.textContent, /請到「工具 → 藍牙連線」/);
  ui.dialog.querySelector("[data-tab=link]").onclick();
  assert.match(ui.dialog.textContent, /連線 否/);
  assert.match(ui.dialog.textContent, /PIN 配對/);
  assert.ok(ui.requests.every(([, method]) => method === "GET"));
});
test("live IONIQ 5 values, cell summary, and read-only fault code results retain units and identifiers", async () => {
  const ui = harness("zh", { enabled: true, onroad: true, running: true,
    live: { state: "polling", profile: "ev", packPower: 12.5, tires: [[33, 27]], cellVoltages: [3.51, 3.52] },
    meta: { ecus: [{ ecu: "7E4", name: "BMS", desc: "고전압 배터리", dids: [] }] },
  });
  await wait();
  const panel = () => ui.dialog.querySelector("[data-obd=body]");
  assert.match(panel().textContent, /電池組功率 12\.50 kW/);
  assert.match(panel().textContent, /左前輪 33\.0 psi · 27 °C/);
  ui.dialog.querySelector("[data-tab=cells]").onclick();
  assert.match(panel().textContent, /平均 3\.515 V.*壓差 10 mV/);
  ui.dialog.querySelector("[data-tab=dtc]").onclick();
  assert.match(panel().textContent, /不會清除故障碼.*7E4 BMS 高壓電池/);
  const button = panel().querySelectorAll("button").find((b) => b.textContent === "讀取");
  button.onclick();
  await wait();
  assert.match(panel().textContent, /P1000-01 09 目前故障, 已確認/);
  assert.doesNotMatch(ui.dialog.textContent, /[\uAC00-\uD7A3]/);
  assert.deepEqual(ui.requests.filter(([, method]) => method === "POST"), [["/api/obd/request", "POST"]]);
});

test("Bluetooth Tools shortcut, adapter purpose, setup help and common errors render in Traditional Chinese", async () => {
  const shortcut = new FakeNode("button"), body = new FakeNode("body");
  const document = { getElementById: () => shortcut, createElement: (tag) => new FakeNode(tag), body };
  const address = "00:00:00:00:00:02";
  const config = { devices: {} };
  const requests = [];
  const ctx = {
    document, window: { addEventListener() {} }, LANG: "zh", REMOTE_ACTIONS: [], setTimeout() {}, clearTimeout() {},
    fetch(url, options) {
      requests.push([url, options?.method ?? "GET"]);
      return Promise.resolve({ ok: true, json: async () => ({
        available: true, radioEnabled: true, adapters: [], config,
        devices: [{ name: "Sample OBD2", address, paired: false, connected: false }],
        runtime: { stationary: true, alive: true, grabbed: [] },
        error: "Scan for the OBD dongle first",
      }) });
    },
  };
  vm.runInNewContext(read("../src/features/tools/bluetooth.js").replace(/^import[^\n]+\n/, "")
    + "\nglobalThis.CarrotBluetooth.init();", ctx);
  assert.equal(shortcut.textContent, "藍牙連線");
  shortcut.onclick();
  await wait();
  assert.match(body.textContent, /停穩並解除巡航/);
  assert.match(body.textContent, /用作藍牙遙控器/);
  assert.match(body.textContent, /用作 OBD2 轉接器（PIN 配對）/);
  assert.match(body.textContent, /請先搜尋 OBD2 轉接器/);
  assert.doesNotMatch(body.textContent, /[\uAC00-\uD7A3]/);
  assert.deepEqual(requests, [["/api/bluetooth", "GET"]]);
});
