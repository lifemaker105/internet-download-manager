// Shared by the worker, options page and isolated content scripts.
const SPOOLIX_DEFAULTS = {
  autoCaptureDownloads: true,
  fileTypes: ["zip", "rar", "7z", "tar", "gz", "exe", "msi", "pdf", "mp4", "mp3",
              "mkv", "avi", "webm", "m3u8", "mpd"],
  minFileSizeKb: 0,
  showInlineButtons: true,
  videoStreamDetection: true,
  defaultSaveCategory: "Auto",
  downloadScoreThreshold: 60,
  showUncertainLinks: false,
  scorerDebugMode: false,
};

async function readSettings() {
  const { settings } = await chrome.storage.sync.get("settings");
  if (settings && settings.showInlineButtons === undefined) {
    settings.showInlineButtons = settings.showInlineIdmButtons;
  }
  // Don't copy legacy bridge credentials or endpoint settings.
  return Object.fromEntries(Object.entries(SPOOLIX_DEFAULTS).map(([key, fallback]) =>
    [key, settings?.[key] ?? fallback]));
}

function webURL(raw) {
  try {
    const url = new URL(raw);
    if (!["http:", "https:"].includes(url.protocol) || url.username || url.password) return null;
    url.hash = "";
    return url;
  } catch {
    return null;
  }
}

function matchesFileType(url, settings) {
  const suffix = url.pathname.split("/").pop().split(".").pop().toLowerCase();
  return settings.fileTypes.includes(suffix);
}
