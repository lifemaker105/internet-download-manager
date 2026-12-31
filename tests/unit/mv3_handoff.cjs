// Execute the actual worker with a minimal offline Chrome API.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const manifest = require("./../../extension/manifest.json");
const event = { addListener() {} };
const calls = [];
let online = false;
let reply;
let created;
const chrome = {
  action: { setBadgeText() {}, setTitle() {} },
  downloads: {
    onCreated: { addListener(fn) { created = fn; } },
    pause() { calls.push("pause"); },
    resume() { calls.push("resume"); },
    cancel() { calls.push("cancel"); },
  },
  storage: {
    sync: { get: async () => ({}) },
    local: { get: async () => ({ cookieOrigins: ["https://example.test"] }) },
  },
  cookies: { getAll: async () => [{ name: "lang", value: "en" }] },
  runtime: {
    id: "test", getURL: path => "chrome-extension://test/" + path,
    onInstalled: event, onMessage: event,
    async sendNativeMessage(host, message) {
      assert.equal(host, "com.spoolix.native_host");
      calls.push(message.action);
      reply = message;
      if (!online) throw Error("Host absent");
      return { ok: true, data: { id: "job" } };
    },
  },
  contextMenus: { onClicked: event },
};
const context = vm.createContext({
  chrome, URL, navigator: { userAgent: "TestBrowser", language: "en" },
  importScripts: file => run("background/" + file),
});
function run(path) {
  vm.runInContext(fs.readFileSync(path, "utf8"), context, { filename: path });
}
run(manifest.background.service_worker);
(async () => {
  const url = "https://example.test/file.zip";
  const sender = { id: "test", tab: { id: 1 }, url: "https://example.test/page#private" };
  const item = { id: 1, url, state: "in_progress", filename: "C:\\dir\\file.zip" };
  await created(item);
  assert.deepEqual(calls.splice(0), ["pause", "add_download", "resume"]);
  online = true;
  await created(item);
  assert.deepEqual(calls.splice(0), ["pause", "add_download", "cancel"]);
  assert.equal(reply.payload.filename, "file.zip");
  assert.equal(reply.payload.cookies, undefined);
  assert.equal((await context.handle({ type: "addDownload", url }, sender)).ok, true);
  assert.equal(reply.payload.headers["User-Agent"], "TestBrowser");
  assert.equal(reply.payload.referer, "https://example.test/page");
  assert.equal(reply.payload.cookies, "lang=en");
  await context.handle({ type: "addDownload", url: "https://elsewhere.test/a" }, sender);
  assert.equal(reply.payload.cookies, undefined);
  assert.equal(reply.payload.referer, "https://example.test/");
  assert.equal((await context.handle({ type: "queueGet" }, sender)).ok, false);
  assert.equal((await context.handle({ type: "queueGet" }, {
    id: "test", url: chrome.runtime.getURL("popup/popup.html")
  })).ok, true);
  assert.equal(reply.action, "list_downloads");

  const isolated = vm.createContext({ URL, fetch() { throw Error("No network expected"); } });
  for (const path of manifest.content_scripts[0].js.filter(p => p.startsWith("shared/"))) {
    vm.runInContext(fs.readFileSync(path, "utf8"), isolated);
  }
  assert(vm.runInContext('new DownloadScorer().scoreSync({url:"https://files.test/download/a.zip",text:"Download"}).score', isolated) >= 60);
})().catch(error => { console.error(error); process.exitCode = 1; });
