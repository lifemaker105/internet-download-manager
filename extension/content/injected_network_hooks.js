// Inspect the isolated world's resource timings only when the user scans.
// No injected page script, patched fetch, or page-controlled message channel.
function detectedMedia() {
  const found = new Set();
  for (const entry of performance.getEntriesByType("resource")) {
    const url = webURL(entry.name);
    if (url && /\.(m3u8|mp4|webm|mpd)$/i.test(url.pathname)) found.add(url.href);
  }
  for (const element of document.querySelectorAll("video, audio, source[src]")) {
    const url = webURL(element.currentSrc || element.src);
    if (url) found.add(url.href);
  }
  return found;
}
