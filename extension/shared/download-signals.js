// Shared lexical scope in the isolated content-script world.

const KNOWN_EXTENSIONS = new Set([
  "zip", "rar", "7z", "tar", "gz", "exe", "msi", "dmg", "apk", "iso", "pdf", "mp4", "mp3", "mkv", "flac", "wav", "epub", "deb", "rpm", "pkg",
]);

const POSITIVE_URL_SEGMENTS = ["/download/", "/dl/", "/get/", "/file/", "/files/", "/attachment/", "/release/", "/dist/", "/assets/", "/media/", "/cdn/"];
const POSITIVE_TEXT_KEYWORDS = ["download", "get", "save", "export", "install", "setup", "update", "release", "version", "v1", "v2", "x64", "x86", "win", "mac", "linux", "apk"];
const NAV_TEXT_KEYWORDS = ["home", "about", "contact", "login", "signup", "register", "blog", "news", "help", "faq", "terms", "privacy", "back", "next", "previous", "more", "read more", "see all", "view all"];
const NAV_SELECTORS = "nav, header, footer, .navbar, .menu, .sidebar, .breadcrumb, .pagination";
const DOWNLOAD_SECTION_HINTS = ["download", "release", "asset", "attachment", "file-list", "dl-section"];
const SCRIPT_HANDLER_EXTENSIONS = [".php", ".asp", ".aspx", ".do", ".action", ".cgi", ".pl", ".py"];

const BINARY_CONTENT_TYPES = [
  "application/octet-stream",
  "application/zip",
  "application/x-msdownload",
  "application/x-rar-compressed",
  "application/pdf",
  "application/x-7z-compressed",
  "application/gzip",
  "application/x-tar",
  "application/vnd.android.package-archive",
  "application/x-apple-diskimage",
  "application/x-iso9660-image",
  "image/tiff",
];
const NEGATIVE_CONTENT_TYPES = ["text/html", "text/plain", "application/json", "text/css", "application/javascript", "text/javascript"];

const NON_DOWNLOAD_DOMAINS = [
  "google.com", "youtube.com", "twitter.com", "facebook.com", "instagram.com", "reddit.com", "wikipedia.org", "linkedin.com", "notion.so", "figma.com",
];

const SKIP_HEAD_DOMAIN_HINTS = ["twitter.com", "facebook.com", "linkedin.com", "youtube.com", "instagram.com", "reddit.com"];

const CDN_HOST_PATTERNS = [
  /^cdn\./i, /^dl\./i, /^download\./i, /^files\./i, /^releases\./i,
];

function isFunction(value) {
  return typeof value === "function";
}

function nowMs() {
  return Date.now();
}

function clampScore(score) {
  if (!Number.isFinite(score)) return 0;
  return Math.max(0, Math.min(100, Math.round(score)));
}

function lower(value) {
  return String(value || "").toLowerCase();
}

function trimText(value) {
  return String(value || "").trim();
}

function safeTextContainsFileInfo(text) {
  const hay = lower(String(text || ""));
  if (!hay) return false;
  const hasSize = /\b\d+(?:\.\d+)?\s?(?:gb|mb|kb)\b/i.test(hay);
  const hasVideoType = /(video\/x-matroska|video\/mp4|matroska|\.mkv\b|\.mp4\b|file\s*type)/i.test(hay);
  return hasSize && hasVideoType;
}

function hostMatches(hostname, baseDomain) {
  const host = lower(hostname);
  const domain = lower(baseDomain);
  return host === domain || host.endsWith(`.${domain}`);
}

function parseUrl(value, baseUrl) {
  try {
    return new URL(String(value || ""), baseUrl || undefined);
  } catch (_) {
    return null;
  }
}

class DownloadSignals {
  constructor(options = {}) {
    this.defaultThreshold = Number(options.defaultThreshold || 60);
    this.debug = Boolean(options.debug);
    this.maxConcurrentHead = Math.max(1, Number(options.maxConcurrentHead || 3));
    this.headTimeoutMs = Math.max(250, Number(options.headTimeoutMs || 2000));
    this.cacheTtlMs = Math.max(1000, Number(options.cacheTtlMs || 60000));
    this.fetchFn = isFunction(options.fetchFn) ? options.fetchFn : (globalThis.fetch ? globalThis.fetch.bind(globalThis) : null);
    this.nowFn = isFunction(options.nowFn) ? options.nowFn : nowMs;

    this.headCache = new Map();
    this.headQueue = [];
    this.activeHeadRequests = 0;
  }

  setDebug(enabled) {
    this.debug = Boolean(enabled);
  }

  _emitSignal(signals, runningTotalRef, points, description) {
    runningTotalRef.value += points;
    signals.push({ points, description, total: runningTotalRef.value });
    if (this.debug) {
      const signed = points >= 0 ? `+${points}` : `${points}`;
      console.debug(`[Spoolix Scorer] Signal: ${signed} ${description}, total: ${runningTotalRef.value}`);
    }
  }

  _finalize(score, signals) {
    const clamped = clampScore(score);
    const verdict = clamped >= 60 ? "download" : (clamped >= 40 ? "unknown" : "page");
    return { score: clamped, signals, verdict };
  }

  _extractInput(linkLike, pageContext = {}, overrides = {}) {
    const pageUrl = String(pageContext.pageUrl || pageContext.url || (globalThis.location ? globalThis.location.href : ""));
    const pageParsed = parseUrl(pageUrl);

    let element = null;
    let hrefRaw = "";
    let href = "";
    let text = "";
    let title = "";
    let target = "";
    let hasDownloadAttribute = false;

    const looksLikeElement = typeof Element !== "undefined" && linkLike instanceof Element;
    if (looksLikeElement) {
      const anchor = linkLike;
      element = anchor;
      hrefRaw = trimText(anchor.getAttribute("href") || anchor.href || "");
      const parsed = parseUrl(hrefRaw, pageUrl);
      href = parsed ? parsed.toString() : "";
      text = trimText(anchor.textContent || "");
      title = trimText(anchor.getAttribute("title") || "");
      target = trimText(anchor.getAttribute("target") || "");
      hasDownloadAttribute = anchor.hasAttribute("download");
    } else {
      hrefRaw = trimText(overrides.hrefRaw || linkLike?.hrefRaw || "");
      href = trimText(overrides.url || linkLike?.url || "");
      if (!href && hrefRaw) {
        const parsed = parseUrl(hrefRaw, pageUrl);
        href = parsed ? parsed.toString() : "";
      }
      text = trimText(overrides.text || linkLike?.text || "");
      title = trimText(overrides.title || linkLike?.title || "");
      target = trimText(overrides.target || linkLike?.target || "");
      hasDownloadAttribute = Boolean(overrides.hasDownloadAttribute || linkLike?.hasDownloadAttribute);
    }

    const parsedUrl = parseUrl(href, pageUrl);

    return {
      element,
      pageUrl,
      pageParsed,
      hrefRaw,
      url: parsedUrl ? parsedUrl.toString() : "",
      parsedUrl,
      text,
      title,
      target,
      hasDownloadAttribute,
      headers: overrides.headers || linkLike?.headers || null,
    };
  }

  _isKnownCdnOrFileHost(parsedUrl) {
    if (!parsedUrl) return false;
    const host = lower(parsedUrl.hostname);
    const full = lower(parsedUrl.toString());
    if (full.includes("github.com/") && full.includes("/releases")) return true;
    if (host.includes("sourceforge.net")) return true;
    if (host === "s3.amazonaws.com" || host === "storage.googleapis.com") return true;
    if (host.endsWith(".blob.core.windows.net")) return true;
    if (host.includes("mediafire.com") || host === "mega.nz") return true;
    if (host === "drive.google.com") return true;
    return CDN_HOST_PATTERNS.some((pattern) => pattern.test(host));
  }

  _isKnownNonDownloadDomain(parsedUrl) {
    if (!parsedUrl) return false;
    const host = lower(parsedUrl.hostname);
    const full = lower(parsedUrl.toString());
    if (full.includes("drive.google.com/file/") || full.includes("drive.google.com/uc?export=download")) {
      return false;
    }
    return NON_DOWNLOAD_DOMAINS.some((domain) => hostMatches(host, domain));
  }

  _hasDownloadSectionAncestor(element) {
    if (!element || typeof element.closest !== "function") return false;
    let cursor = element;
    for (let i = 0; i < 7 && cursor; i += 1) {
      const idVal = lower(cursor.id || "");
      const classVal = lower(typeof cursor.className === "string" ? cursor.className : "");
      if (DOWNLOAD_SECTION_HINTS.some((hint) => idVal.includes(hint) || classVal.includes(hint))) {
        return true;
      }
      cursor = cursor.parentElement;
    }
    return false;
  }

  _hasNavigationAncestor(element) {
    if (!element || typeof element.closest !== "function") return false;
    return Boolean(element.closest(NAV_SELECTORS));
  }

  _findPathExtension(parsedUrl) {
    if (!parsedUrl) return "";
    const path = String(parsedUrl.pathname || "");
    const last = path.split("/").pop() || "";
    const idx = last.lastIndexOf(".");
    if (idx <= 0 || idx === last.length - 1) return "";
    return lower(last.slice(idx + 1));
  }

  _looksLikePagePath(parsedUrl) {
    if (!parsedUrl) return true;
    const path = lower(parsedUrl.pathname || "");
    if (!path || path === "/") return true;
    if (path.endsWith("/")) return true;
    if (/\.(html?|php|aspx?)$/.test(path)) return true;
    const ext = this._findPathExtension(parsedUrl);
    return !ext;
  }

  _containsPositiveText(text, title) {
    const hay = lower(`${text} ${title}`);
    return POSITIVE_TEXT_KEYWORDS.some((k) => hay.includes(k));
  }

  _hasDownloadServerText(text, title) {
    const hay = trimText(`${text} ${title}`);
    return /download\s*[\[\(].*[\]\)]/i.test(hay);
  }

  _startsWithDownload(text) {
    return lower(trimText(text)).startsWith("download");
  }

  _pageHasNearbyFileInfo(element) {
    if (typeof document === "undefined") return false;

    const localScope = element && typeof element.closest === "function"
      ? element.closest("article, section, main, div, li, td, tr, table")
      : null;

    const localRoot = localScope || document;
    const hasHintNode = Boolean(localRoot.querySelector?.('[class*="file"], [class*="info"], [class*="detail"], table'));
    const hasInfoText = safeTextContainsFileInfo(localRoot.textContent || "");
    if (hasHintNode && hasInfoText) {
      return true;
    }

    const pageHasHintNode = Boolean(document.querySelector?.('[class*="file"], [class*="info"], [class*="detail"], table'));
    const pageHasInfoText = safeTextContainsFileInfo(document.body?.textContent || "");
    return pageHasHintNode && pageHasInfoText;
  }

  _hasDownloadIcon(linkElement) {
    if (!linkElement || typeof linkElement.querySelector !== "function") {
      return false;
    }
    return Boolean(linkElement.querySelector('img, svg, i[class*="download"], span[class*="icon"]'));
  }

  _isCommonNavText(text, title) {
    const hay = lower(trimText(text || title));
    return NAV_TEXT_KEYWORDS.includes(hay);
  }

  _hasDownloadPathHint(parsedUrl) {
    if (!parsedUrl) return false;
    const path = lower(parsedUrl.pathname || "");
    return POSITIVE_URL_SEGMENTS.some((segment) => path.includes(segment));
  }

  _isScriptRedirectHandler(parsedUrl) {
    if (!parsedUrl) return false;
    const path = lower(parsedUrl.pathname || "");
    return SCRIPT_HANDLER_EXTENSIONS.some((ext) => path.endsWith(ext));
  }

  _hasFileQueryHint(parsedUrl) {
    if (!parsedUrl || !parsedUrl.searchParams) return false;
    const keys = ["file", "filename", "name", "download", "attachment", "target", "path", "id"];
    for (const key of keys) {
      const val = trimText(parsedUrl.searchParams.get(key) || "");
      if (!val) continue;
      if (/\.[a-z0-9]{2,6}(?:$|\?)/i.test(val) || /\.[a-z0-9]{2,6}$/i.test(val)) {
        return true;
      }
    }
    return false;
  }

  _matchesSpecialCase(parsedUrl) {
    if (!parsedUrl) return null;
    const full = lower(parsedUrl.toString());
    if (full.includes("drive.google.com/file/") || full.includes("drive.google.com/uc?export=download")) {
      return { points: 60, description: "Google Drive file link" };
    }
    if (/^https?:\/\/github\.com\/[^/]+\/[^/]+\/releases\/download\//i.test(parsedUrl.toString())) {
      return { points: 80, description: "GitHub releases asset" };
    }
    if (/^https?:\/\/([^.]+\.)?dropbox\.com\/s\//i.test(parsedUrl.toString())) {
      const dl = parsedUrl.searchParams.get("dl");
      if (dl === "1" || dl === "0") {
        return { points: 70, description: "Dropbox direct file link" };
      }
    }
    if (full.includes("onedrive.live.com/download")) {
      return { points: 60, description: "OneDrive direct download" };
    }
    return null;
  }

  _isNeverDownloadPattern(inputData) {
    const raw = lower(inputData.hrefRaw || inputData.url || "");
    const url = inputData.parsedUrl;
    const full = lower(url ? url.toString() : raw);

    if (!raw && !url) return true;
    if (raw === "#" || raw.startsWith("#")) return true;
    if (/^(mailto:|tel:|javascript:)/i.test(raw)) return true;
    if (full.includes("twitter.com/intent") || full.includes("facebook.com/sharer") || full.includes("linkedin.com/share")) return true;
    if (/\/(login|logout|signin|oauth|auth)\b/i.test(full)) return true;
    if (/utm_source=|[?&]ref=|\/click\?/i.test(full)) return true;
    if (full.startsWith("data:")) return true;
    return false;
  }

}
