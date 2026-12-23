import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import vm from "node:vm";

test("Traditional Chinese pack covers English keys and interpolation placeholders", () => {
  const ctx = vm.createContext({ window: {} });
  for (const name of ["registry", "en", "ko", "zh"]) {
    vm.runInContext(readFileSync(new URL("../js/translations/" + name + ".js", import.meta.url), "utf8"), ctx);
  }
  const { packs } = ctx.window.CarrotTranslations;
  assert.equal(packs.zh.nativeName, "繁體中文");
  const tokens = s => typeof s === "string" ? [...s.matchAll(/\{([a-zA-Z_][a-zA-Z0-9_]*)\}/g)].map(m => m[1]).sort().join(",") : "";
  for (const section of ["strings", "actionLabels", "errorMessages", "driveModes"]) {
    for (const [key, value] of Object.entries(packs.en[section])) {
      assert.ok(Object.hasOwn(packs.zh[section], key), "Missing " + section + "." + key);
      assert.equal(tokens(packs.zh[section][key]), tokens(value), "Placeholder mismatch: " + key);
    }
  }
  assert.equal(packs.zh.driveModes.eco, "節能");
  assert.equal(packs.zh.driveModes.sport, "動態");
});

test("fresh web UI defaults to Traditional Chinese and preserves explicit choices", () => {
  const root = new URL("../js/", import.meta.url);
  const prefix = readFileSync(new URL("shared/i18n.js", root), "utf8").split("/* ── Friendly error")[0];
  for (const [web, stored, device, expected] of [
    ["", "", "", "zh"], ["en", "ko", "zh-CHT", "en"],
    ["", "ko", "en", "ko"], ["", "", "en", "en"],
    ["", "", "zh-CHT", "zh"], ["", "", "ko", "ko"],
  ]) {
    const ctx = vm.createContext({
      window: { __CARROT_BOOTSTRAP__: { webSettings: { web_language: web }, deviceLanguage: device } },
      navigator: { language: "en-US", languages: ["en-US"] },
      localStorage: { getItem: () => stored }, LANG_STORAGE_KEY: "carrot_web_lang",
    });
    for (const name of ["registry", "en", "ko", "zh"]) {
      vm.runInContext(readFileSync(new URL("translations/" + name + ".js", root), "utf8"), ctx);
    }
    vm.runInContext(prefix, ctx);
    assert.equal(vm.runInContext("LANG", ctx), expected);
    assert.ok(ctx.window.CarrotDeviceLanguageOptions.some(option => option.code === "zh-CHT"));
  }
});

test("maintenance controls use localized labels rather than hardcoded English", () => {
  const source = readFileSync(new URL("../js/shared/i18n.js", import.meta.url), "utf8");
  for (const [id, key] of Object.entries({
    btnGitBranch: "change_branch", btnGitResetRepo: "reset_repo",
    btnDeviceLang: "device_lang", btnResetCalib: "reset_calib",
    btnSendTmuxLog: "capture_tmux", btnSendTmuxServerLog: "send_tmux",
    btnDeleteVideos: "delete_all_videos", btnDeleteLogs: "delete_all_logs",
    btnRebuildAll: "rebuild_all", btnReboot: "reboot",
  })) {
    assert.ok(source.includes('setText("' + id + '", getUIText("' + key + '"'));
  }
});

test("Bluetooth dialog has complete zh labels, retaining en/ko and action tokens", () => {
  const source = readFileSync(new URL("../src/features/tools/bluetooth.js", import.meta.url), "utf8");
  const words = vm.runInNewContext(source.slice(source.indexOf("const WORDS"), source.indexOf("const DEFAULTS")) + "\nWORDS");
  assert.deepEqual(Object.keys(words.zh).sort(), Object.keys(words.en).sort());
  assert.deepEqual(Object.keys(words.ko).sort(), Object.keys(words.en).sort());
  for (const lang of ["zh", "ko", "en", "unknown"]) {
    const selector = source.match(/const t = \(key\) => [^;]+;/)[0];
    const title = vm.runInNewContext(selector + '\nt("title")', { WORDS: words, LANG: lang });
    assert.equal(title, words[lang]?.title || words.zh.title);
  }
  assert.match(words.zh.testing, /不會傳送車輛指令/);
  assert.match(words.zh.help, /靜止且巡航輔助已解除/);
  assert.match(words.zh.gestures, /350.*700.*500/);
  assert.match(words.zh.multi, /400/);
  assert.match(words.zh.blinkHelp, /3\.2/);
});

test("external model and eGPU dynamic labels have explicit translations in all supported languages", () => {
  for (const [file, decl, prefix] of [["egpu_model.js", "FALLBACK_STRINGS", "egpu_model_"], ["model_library.js", "EN", "model_library_"]]) {
    const source = readFileSync(new URL("../src/features/tools/" + file, import.meta.url), "utf8");
    const dict = vm.runInNewContext("(" + source.match(new RegExp("const " + decl + " = (\\{[\\s\\S]*?\\n\\});"))[1] + ")");
    for (const lang of ["zh", "en", "ko"]) {
      let strings;
      vm.runInNewContext(readFileSync(new URL("../js/translations/" + lang + ".js", import.meta.url), "utf8"), {window:{CarrotTranslations:{register(_, pack){strings = pack.strings;}}}});
      for (const key of Object.keys(dict)) assert.ok(strings[prefix + key], `${lang}: ${prefix + key}`);
      if (lang === "zh" && prefix === "model_library_") {
        assert.match(strings.model_library_help, /停車、熄火並保持網路連線/);
        assert.match(strings.model_library_noo, /導航輔助/);
        assert.match(strings.model_library_saved, /重新啟動/);
      }
    }
  }
});

test("compact HUD translates known slowdown sources without altering unknown source IDs or English", () => {
  const source = readFileSync(new URL("../js/realtime/mini_hud.js", import.meta.url), "utf8");
  const selector = source.slice(source.indexOf("  function shortLabel("), source.indexOf("  function measure("));
  const document = {documentElement:{lang:"zh-Hant-TW"}};
  const ctx = vm.createContext({ document, DETAIL_LABEL_LENGTH: 3 });
  vm.runInContext(selector, ctx);
  for (const [raw, label] of [["vTurn","vTurn"],["PRE","PRE"],["OSM","OSM"],["NOO","NOO"],["gas","GAS"],["route","ROUTE"],["atc","ATC"],["atc2","ATC2"],["tbt","TBT"],["unknown","UNK"]]) {
    assert.equal(vm.runInContext("localizedSource("+JSON.stringify(raw)+")", ctx), label);
  }
  document.documentElement.lang = "en";
  assert.equal(vm.runInContext('localizedSource("vTurn")', ctx), "VTU");
  document.documentElement.lang = "ko";
  assert.equal(vm.runInContext('localizedSource("PRE")', ctx), "PRE");
  assert.match(source, /elements\.tempLabel\][\s\S]*?measure\(element\?\.textContent/);
});

test("settings catalog includes Traditional Chinese menu, JetLink and HUD options", () => {
  const catalog = JSON.parse(readFileSync(new URL("../../../carrot_settings.json", import.meta.url), "utf8"));
  const byName = Object.fromEntries(catalog.params.map(p => [p.name,p]));
  assert.equal(catalog.menu[0].id, "ATC");
  assert.equal(catalog.menu[0].zh, "導航連動 · NAVI／vNAVI");
  const navigation = catalog.menu[0].groups;
  assert.equal(navigation.find(group => group.id === "ATC_GENERAL").zh, "外部 NAVI（高德）與共用設定");
  assert.equal(navigation.find(group => group.id === "ATC_VNAVI").zh, "原廠 vNAVI ATC");
  assert.equal(catalog.menu.find(item => item.id === "DRIVING").zh, "駕駛控制");
  assert.match(byName.JetlinkWifiEnabled.ctitle, /無線連線/);
  assert.match(byName.ModelCurveCenteringV15ClosedCourse.cdescr, /封閉場地/);
  assert.match(byName.ClusterHudCameraViewMode.ctitle, /攝影機視角/);
  assert.equal(byName.ClusterHudPanelLayout.options.zh.length, byName.ClusterHudPanelLayout.options.en.length);
});

test("audited runtime fallbacks and settings description are localized", () => {
  const ctx = vm.createContext({ window: {} });
  for (const name of ["registry", "en", "ko", "zh"]) {
    vm.runInContext(readFileSync(new URL("../js/translations/" + name + ".js", import.meta.url), "utf8"), ctx);
  }
  const {packs} = ctx.window.CarrotTranslations;
  for (const key of ["playback_failed", "replay_playback_controls", "setting_not_found", "setting_value_previous", "setting_value_next",
      "branch_count_many", "vehicle_model_count", "display_load_failed", "model_library_hidden", "model_library_pending",
      "model_library_unknown", "model_library_protected", "model_library_confirm"]) {
    assert.match(packs.zh.strings[key], /[\u3400-\u9fff]/, key);
  }
  const catalog = JSON.parse(readFileSync(new URL("../../../carrot_settings.json", import.meta.url), "utf8"));
  assert.match(catalog.params.find(p => p.name === "TrafficStopDistanceAdjust").cdescr, /靜止車輛/);
});
