importScripts("../shared/rule_engine.js");

const NATIVE_HOST = "com.spoolix.native_host";
const FALLBACK = "Spoolix native host unavailable. Check the desktop installation.";
const MENU = "spoolix-download";
const PAUSE_MS = 5 * 60 * 1000;

async function native(action, payload = {}) {
  try {
    const reply = await chrome.runtime.sendNativeMessage(NATIVE_HOST, { action, payload });
    if (reply?.ok && reply.data) return reply;
    return { ok: false, error: reply?.error || FALLBACK };
  } catch {
    return { ok: false, error: FALLBACK };
  }
}

async function report(result) {
  await chrome.action.setBadgeText({ text: result.ok ? "" : "!" });
  await chrome.action.setTitle({ title: result.ok ? "Spoolix Bridge" : result.error });
}

async function cookieHeader(target, page) {
  // Only forward cookies scoped by the browser to this exact download and page origin.
  if (!page || target.origin !== page.origin || !chrome.cookies) return "";
  const { cookieOrigins = [] } = await chrome.storage.local.get("cookieOrigins");
  if (!cookieOrigins.includes(target.origin)) return "";
  const cookies = await chrome.cookies.getAll({ url: target.href });
  return cookies.map(({ name, value }) => name + "=" + value).join("; ");
}

async function capture(raw, pageURL, filename, settings, explicit = true) {
  const target = webURL(raw);
  if (!target) return { ok: false, error: "Select an HTTP or HTTPS file." };
  const page = webURL(pageURL);
  const headers = {
    "User-Agent": navigator.userAgent,
    "Accept-Language": navigator.language,
    Accept: "*/*",
  };
  const payload = { url: target.href, headers, category: settings.defaultSaveCategory };
  const basename = filename?.split(/[\\/]/).pop();
  if (basename) payload.filename = basename;
  if (page && !(page.protocol === "https:" && target.protocol === "http:")) {
    payload.referer = page.origin === target.origin ? page.href : page.origin + "/";
  }
  // Never send a page's cookies to third-party HLS segment URLs.
  if (explicit && !target.pathname.toLowerCase().endsWith(".m3u8")) {
    try {
      const cookies = await cookieHeader(target, page);
      if (cookies) payload.cookies = cookies;
    } catch {
      return { ok: false, error: "Cookie permission unavailable. Check Spoolix settings." };
    }
  }
  const result = await native("add_download", payload);
  if (result.ok && !result.data.id) return { ok: false, error: "Spoolix did not confirm the download." };
  return result;
}

async function pauseUntil() {
  const { pausedUntil = 0 } = await chrome.storage.local.get("pausedUntil");
  return pausedUntil;
}

async function captureBrowserDownload(item) {
  if (item.byExtensionId || item.incognito || item.state !== "in_progress" || item.paused) return;
  const url = webURL(item.finalUrl || item.url);
  const settings = await readSettings();
  if (!url || !settings.autoCaptureDownloads || !matchesFileType(url, settings)
      || Date.now() < await pauseUntil()
      || (item.totalBytes >= 0 && item.totalBytes < settings.minFileSizeKb * 1024)) return;
  // Don't interfere with a completed download or cancel before CoreManager accepts.
  await chrome.downloads.pause(item.id);
  let accepted = false;
  try {
    const result = await capture(url.href, item.referrer, item.filename, settings, false);
    if (result.ok) {
      await chrome.downloads.cancel(item.id);
      accepted = true;
    }
    await report(result);
  } finally {
    if (!accepted) await chrome.downloads.resume(item.id);
  }
}

chrome.downloads.onCreated.addListener((item) => {
  return captureBrowserDownload(item).catch(() => report({ ok: false, error: "Browser download handoff failed." }));
});

chrome.runtime.onInstalled.addListener(async () => {
  await chrome.contextMenus.removeAll();
  chrome.contextMenus.create({
    id: MENU, title: "Download with Spoolix", contexts: ["link", "audio", "video", "image"],
    targetUrlPatterns: ["http://*/*", "https://*/*"],
  });
  await chrome.storage.local.remove("bridgeAuth");
});

chrome.contextMenus.onClicked.addListener(async (info, tab) => {
  if (info.menuItemId !== MENU || tab?.incognito) return;
  const result = await capture(info.srcUrl || info.linkUrl, info.pageUrl, "", await readSettings());
  await report(result);
});

async function scan() {
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  if (tab?.incognito || !webURL(tab?.url)) throw new Error("Page unavailable");
  const result = await chrome.tabs.sendMessage(tab.id, { type: "scanPageForBatch" });
  return { items: result.items.slice(0, 100), page: tab.url };
}

async function handle(message, sender) {
  if (sender.id !== chrome.runtime.id || sender.tab?.incognito) {
    return { ok: false, error: "Unsupported sender" };
  }
  if (message.type === "addDownload" && sender.tab && webURL(sender.url)) {
    const result = await capture(message.url, sender.url, message.filename, await readSettings());
    await report(result);
    return result;
  }
  // Page scripts cannot list or control the queue, or submit batches.
  if (!["popup/popup.html", "options/options.html"].some(p => chrome.runtime.getURL(p) === sender.url)) {
    return { ok: false, error: "Unsupported sender" };
  }
  switch (message.type) {
    case "pingBridge":
      return native("health");
    case "queueGet":
      return native("list_downloads");
    case "queueAction":
      return native("command", { id: message.id, command: message.action });
    case "getCaptureBlockingStatus":
    case "toggleCapturePause": {
      const settings = await readSettings();
      let pausedUntil = await pauseUntil();
      if (message.type === "toggleCapturePause") {
        pausedUntil = pausedUntil > Date.now() ? 0 : Date.now() + PAUSE_MS;
        await chrome.storage.local.set({ pausedUntil });
      }
      const mode = !settings.autoCaptureDownloads ? "disabled" : pausedUntil > Date.now() ? "paused" : "active";
      return { ok: true, mode, pausedUntil };
    }
    case "scanActiveTab":
      return { ok: true, ...(await scan()) };
    case "batchDownload": {
      const { page, items } = await scan();
      const settings = await readSettings();
      let added = 0;
      for (const item of items) {
        const result = await capture(item.url, page, item.filename, settings, false);
        if (!result.ok) return { ...result, added };
        added++;
      }
      return { ok: true, added };
    }
    default:
      return { ok: false, error: "Unsupported action" };
  }
}

chrome.runtime.onMessage.addListener((message, sender, respond) => {
  handle(message, sender).then(respond, () => respond({ ok: false, error: "Spoolix cannot access this page." }));
  return true;
});
