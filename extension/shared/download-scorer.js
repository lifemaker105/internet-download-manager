class DownloadScorer extends DownloadSignals {
  _applyUrlAndDomSignals(inputData) {
    const signals = [];
    const total = { value: 0 };
    const parsedUrl = inputData.parsedUrl;
    const url = inputData.url;

    if (!url) {
      return this._finalize(0, signals);
    }

    const lowerUrl = lower(url);
    if (lowerUrl.startsWith("data:")) {
      this._emitSignal(signals, total, -100, "Data URI ignored");
      return this._finalize(0, signals);
    }

    if (hostMatches(parsedUrl?.hostname || "", "youtube.com") || hostMatches(parsedUrl?.hostname || "", "youtu.be")) {
      this._emitSignal(signals, total, -100, "YouTube URLs are excluded");
      return this._finalize(0, signals);
    }

    if (lowerUrl.startsWith("blob:")) {
      this._emitSignal(signals, total, 50, "Blob URL uncertain by default");
    }

    if (this._isNeverDownloadPattern(inputData)) {
      this._emitSignal(signals, total, -40, "Known non-download URL pattern");
    }

    const specialCase = this._matchesSpecialCase(parsedUrl);
    if (specialCase) {
      this._emitSignal(signals, total, specialCase.points, specialCase.description);
    }

    const ext = this._findPathExtension(parsedUrl);
    if (ext && KNOWN_EXTENSIONS.has(ext)) {
      this._emitSignal(signals, total, 40, `File extension .${ext}`);
    }

    if (this._hasDownloadPathHint(parsedUrl)) {
      this._emitSignal(signals, total, 15, "URL contains download keyword segment");
    }

    if (this._isScriptRedirectHandler(parsedUrl)) {
      this._emitSignal(signals, total, -18, "URL uses script redirect handler path");
      if (this._hasFileQueryHint(parsedUrl)) {
        this._emitSignal(signals, total, 12, "Query contains filename-like file parameter");
      }
    }

    if (this._containsPositiveText(inputData.text, inputData.title)) {
      this._emitSignal(signals, total, 10, "Link text/title contains download keyword");
    }

    if (this._hasDownloadServerText(inputData.text, inputData.title)) {
      this._emitSignal(signals, total, 35, "Link text contains download server pattern");
    }

    if (this._startsWithDownload(inputData.text)) {
      this._emitSignal(signals, total, 20, "Link text starts with download");
    }

    if (this._pageHasNearbyFileInfo(inputData.element)) {
      this._emitSignal(signals, total, 15, "Nearby page section shows file metadata");
    }

    if (this._hasDownloadIcon(inputData.element)) {
      this._emitSignal(signals, total, 10, "Link contains download icon element");
    }

    if (inputData.hasDownloadAttribute) {
      this._emitSignal(signals, total, 25, "Anchor has download attribute");
    }

    if (parsedUrl && !/\.(html?|php|aspx?)$/i.test(parsedUrl.pathname || "") && !(parsedUrl.pathname || "").endsWith("/")) {
      this._emitSignal(signals, total, 10, "File-like path with no page suffix");
    }

    if (this._isKnownCdnOrFileHost(parsedUrl)) {
      this._emitSignal(signals, total, 20, "Known CDN/file host domain");
    }

    if (this._hasDownloadSectionAncestor(inputData.element)) {
      this._emitSignal(signals, total, 10, "Link appears inside download/release section");
    }

    const sameHost = Boolean(inputData.pageParsed && parsedUrl && lower(inputData.pageParsed.hostname) === lower(parsedUrl.hostname));
    if (sameHost && this._looksLikePagePath(parsedUrl)) {
      this._emitSignal(signals, total, -40, "Same-domain page-style URL");
    }

    if (this._hasNavigationAncestor(inputData.element)) {
      this._emitSignal(signals, total, -50, "Link is inside navigation container");
    }

    if (this._isCommonNavText(inputData.text, inputData.title)) {
      this._emitSignal(signals, total, -30, "Link text matches common navigation phrase");
    }

    if (this._isKnownNonDownloadDomain(parsedUrl)) {
      this._emitSignal(signals, total, -30, "Known non-download domain");
    }

    const looksLikePage = this._looksLikePagePath(parsedUrl);
    const noDownloadHints = !this._hasDownloadPathHint(parsedUrl) && !inputData.hasDownloadAttribute;
    if (!inputData.target && looksLikePage && noDownloadHints) {
      this._emitSignal(signals, total, -15, "Same-tab navigation with no download hint");
    }

    return this._finalize(total.value, signals);
  }

  _applyHeadSignals(baseResult, headResult) {
    if (!headResult || !headResult.headers) {
      return baseResult;
    }

    const signals = [...baseResult.signals];
    const total = { value: baseResult.score };
    const disposition = lower(headResult.headers["content-disposition"] || "");
    const contentType = lower(headResult.headers["content-type"] || "").split(";")[0].trim();
    const contentLength = Number(headResult.headers["content-length"] || 0);

    if (disposition.includes("attachment")) {
      this._emitSignal(signals, total, 35, "Content-Disposition attachment header");
    }

    const isVideoAudio = contentType.startsWith("video/") || contentType.startsWith("audio/");
    const isBinaryType = BINARY_CONTENT_TYPES.includes(contentType) || isVideoAudio;
    const isNegativeType = NEGATIVE_CONTENT_TYPES.includes(contentType);

    if (isBinaryType) {
      this._emitSignal(signals, total, 30, `Binary/media content type ${contentType}`);
    }

    if (contentLength > 1024 * 1024) {
      this._emitSignal(signals, total, 15, "Content-Length above 1MB");
      if (contentLength > 10 * 1024 * 1024) {
        this._emitSignal(signals, total, 10, "Content-Length above 10MB bonus");
      }
    }

    if (contentType === "text/html") {
      this._emitSignal(signals, total, -50, "HEAD returned text/html");
    } else if (isNegativeType) {
      this._emitSignal(signals, total, -15, `HEAD returned page-like content type ${contentType}`);
    }

    return this._finalize(total.value, signals);
  }

  scoreSync(linkLike, pageContext = {}, overrides = {}) {
    const input = this._extractInput(linkLike, pageContext, overrides);
    let result = this._applyUrlAndDomSignals(input);
    if (overrides.headResult) {
      result = this._applyHeadSignals(result, overrides.headResult);
    }
    return result;
  }

  _shouldHeadRequest(scoreResult, input) {
    if (!this.fetchFn) return false;
    if (scoreResult.score < 30 || scoreResult.score > 70) return false;
    const parsedUrl = input.parsedUrl;
    if (!parsedUrl) return false;
    const protocol = lower(parsedUrl.protocol || "");
    if (!(protocol === "http:" || protocol === "https:")) return false;
    const raw = lower(input.hrefRaw || "");
    if (raw.startsWith("#") || raw === "#") return false;
    if (/^(mailto:|tel:|javascript:)/i.test(raw)) return false;
    if (this._isKnownNonDownloadDomain(parsedUrl) && !lower(parsedUrl.toString()).includes("drive.google.com/file/")) return false;
    if (SKIP_HEAD_DOMAIN_HINTS.some((domain) => hostMatches(parsedUrl.hostname, domain))) return false;
    if (this.headCache.has(input.url)) {
      const cached = this.headCache.get(input.url);
      if (cached && cached.expiresAt > this.nowFn()) {
        return true;
      }
    }
    return true;
  }

  _withTimeoutAbort(timeoutMs) {
    const controller = typeof AbortController !== "undefined" ? new AbortController() : null;
    let timeoutId = null;
    if (controller && timeoutMs > 0) {
      timeoutId = setTimeout(() => controller.abort(), timeoutMs);
    }
    return {
      signal: controller ? controller.signal : undefined,
      dispose: () => {
        if (timeoutId) clearTimeout(timeoutId);
      },
    };
  }

  async _fetchHeadWithRedirects(url) {
    if (!this.fetchFn) {
      return { ok: false };
    }

    const abort = this._withTimeoutAbort(this.headTimeoutMs);
    try {
      let current = url;
      for (let i = 0; i < 3; i += 1) {
        const response = await this.fetchFn(current, {
          method: "HEAD",
          redirect: "manual",
          signal: abort.signal,
          credentials: "omit",
          cache: "no-store",
        });

        const status = Number(response?.status || 0);
        const location = response?.headers?.get ? response.headers.get("location") : "";
        const isRedirect = status >= 300 && status < 400 && location;
        if (isRedirect && i < 2) {
          current = new URL(location, current).toString();
          continue;
        }

        const headers = {};
        if (response?.headers?.forEach) {
          response.headers.forEach((value, key) => {
            headers[lower(key)] = String(value || "");
          });
        }

        return {
          ok: Boolean(response?.ok),
          status,
          finalUrl: current,
          headers,
        };
      }
      return { ok: false };
    } catch (_) {
      try {
        await this.fetchFn(url, {
          method: "HEAD",
          mode: "no-cors",
          signal: abort.signal,
          credentials: "omit",
          cache: "no-store",
        });
        return {
          ok: true,
          status: 0,
          finalUrl: url,
          headers: null,
          noCors: true,
        };
      } catch (_) {
        return { ok: false, finalUrl: url, headers: null };
      }
    } finally {
      abort.dispose();
    }
  }

  _enqueueHead(url) {
    return new Promise((resolve) => {
      this.headQueue.push({ url, resolve });
      this._drainHeadQueue();
    });
  }

  _drainHeadQueue() {
    if (this.activeHeadRequests >= this.maxConcurrentHead) {
      return;
    }
    const next = this.headQueue.shift();
    if (!next) return;

    this.activeHeadRequests += 1;
    this._fetchHeadWithRedirects(next.url)
      .then((result) => next.resolve(result || { ok: false }))
      .catch(() => next.resolve({ ok: false }))
      .finally(() => {
        this.activeHeadRequests = Math.max(0, this.activeHeadRequests - 1);
        this._drainHeadQueue();
      });
  }

  async _getHeadResult(url) {
    const cached = this.headCache.get(url);
    const now = this.nowFn();
    if (cached && cached.expiresAt > now) {
      return cached.value;
    }

    const fresh = await this._enqueueHead(url);
    this.headCache.set(url, {
      value: fresh,
      expiresAt: now + this.cacheTtlMs,
    });
    return fresh;
  }

  async score(linkLike, pageContext = {}, overrides = {}) {
    const input = this._extractInput(linkLike, pageContext, overrides);
    if (!input.url) {
      return this._finalize(0, []);
    }

    const baseResult = this.scoreSync(linkLike, pageContext, overrides);
    if (!this._shouldHeadRequest(baseResult, input)) {
      return baseResult;
    }

    const headResult = await this._getHeadResult(input.url);
    if (!headResult || (!headResult.headers && !headResult.finalUrl)) {
      return baseResult;
    }

    if (headResult.finalUrl && headResult.finalUrl !== input.url) {
      const rescored = this.scoreSync(linkLike, pageContext, {
        ...overrides,
        url: headResult.finalUrl,
        headResult,
      });
      return rescored;
    }

    return this.scoreSync(linkLike, pageContext, {
      ...overrides,
      headResult,
    });
  }
}
