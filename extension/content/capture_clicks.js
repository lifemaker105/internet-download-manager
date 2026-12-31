(() => {
  const scorer = new DownloadScorer();
  const buttons = new Map();
  let settings = SPOOLIX_DEFAULTS;
  let scheduled = false;

  function candidate(anchor) {
    const url = webURL(anchor.href);
    if (!url || anchor.getAttribute("href")?.startsWith("#")) return null;
    const { score } = scorer.scoreSync(anchor, { pageUrl: location.href });
    const threshold = settings.showUncertainLinks ? 40 : settings.downloadScoreThreshold;
    if (!anchor.hasAttribute("download") && !matchesFileType(url, settings) && score < threshold) return null;
    return { url: url.href, filename: anchor.download, score };
  }

  function scan() {
    const links = new Map();
    for (const anchor of document.links) {
      const item = candidate(anchor);
      if (item) links.set(item.url, item);
      if (links.size >= 100) break;
    }
    if (settings.videoStreamDetection) {
      for (const url of detectedMedia()) {
        if (!links.has(url)) links.set(url, { url });
      }
    }
    return [...links.values()].slice(0, 100);
  }

  function decorate(anchor, item) {
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = "+ Spoolix";
    button.title = settings.scorerDebugMode ? "Download score " + item.score : "Download with Spoolix";
    button.style.cssText = "margin-left:6px;border:0;border-radius:12px;padding:3px 8px;" +
      "color:white;background:#116b50;cursor:pointer;font:600 12px system-ui";
    button.addEventListener("click", async event => {
      event.preventDefault();
      event.stopPropagation();
      if (!event.isTrusted || button.disabled) return;
      const current = candidate(anchor);
      if (!current || current.url !== item.url) return;
      button.disabled = true;
      button.textContent = "Sending…";
      try {
        const result = await chrome.runtime.sendMessage({ type: "addDownload", ...current });
        button.textContent = result.ok ? "✓ Spoolix" : "Spoolix unavailable";
        button.title = result.ok ? "Added to Spoolix" : result.error;
      } catch {
        button.textContent = "Spoolix unavailable";
        button.title = "Reload this page after enabling the extension.";
      } finally {
        setTimeout(() => {
          button.textContent = "+ Spoolix";
          button.disabled = false;
        }, 2500);
      }
    });
    buttons.set(anchor, { button, url: item.url });
    anchor.after(button);
  }

  function refresh() {
    scheduled = false;
    for (const [anchor, { button, url }] of buttons) {
      if (!anchor.isConnected || !button.isConnected || webURL(anchor.href)?.href !== url) {
        button.remove();
        buttons.delete(anchor);
      }
    }
    if (!settings.showInlineButtons) return;
    for (const anchor of document.querySelectorAll("a[href]")) {
      if (buttons.size >= 50) break;
      if (buttons.has(anchor)) continue;
      const item = candidate(anchor);
      if (item) decorate(anchor, item);
    }
  }

  async function reload() {
    settings = await readSettings();
    scorer.setDebug(settings.scorerDebugMode);
    for (const { button } of buttons.values()) button.remove();
    buttons.clear();
    refresh();
  }

  chrome.storage.onChanged.addListener((changes, area) => {
    if (area === "sync" && changes.settings) reload();
  });
  chrome.runtime.onMessage.addListener((message, sender, respond) => {
    if (sender.id === chrome.runtime.id && message.type === "scanPageForBatch") {
      respond({ items: scan() });
    }
  });
  new MutationObserver(() => {
    if (scheduled || !settings.showInlineButtons) return;
    scheduled = true;
    setTimeout(refresh, 250);
  }).observe(document.documentElement, {
    childList: true, subtree: true, attributes: true, attributeFilter: ["href", "download"],
  });
  reload();
})();
