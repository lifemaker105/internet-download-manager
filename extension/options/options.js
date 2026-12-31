const state = { settings: {}, fileTypes: [] };

const el = {
  origins: document.getElementById("origins"),
  nav: document.getElementById("sidebarNav"),
  status: document.getElementById("status"),
  autoCaptureSwitch: document.getElementById("autoCaptureSwitch"),
  autoCapture: document.getElementById("autoCapture"),
  minFileSizeKb: document.getElementById("minFileSizeKb"),
  newExt: document.getElementById("newExt"),
  addExt: document.getElementById("addExt"),
  extTags: document.getElementById("extTags"),
  inlineSwitch: document.getElementById("inlineSwitch"),
  inlineButtons: document.getElementById("inlineButtons"),
  streamSwitch: document.getElementById("streamSwitch"),
  streamDetect: document.getElementById("streamDetect"),
  uncertainSwitch: document.getElementById("uncertainSwitch"),
  uncertainLinks: document.getElementById("uncertainLinks"),
  scorerDebugSwitch: document.getElementById("scorerDebugSwitch"),
  scorerDebugMode: document.getElementById("scorerDebugMode"),
  scoreThreshold: document.getElementById("scoreThreshold"),
  scoreThresholdValue: document.getElementById("scoreThresholdValue"),
  defaultCategory: document.getElementById("defaultCategory"),
  saveAll: document.getElementById("saveAll"),
};

function setStatus(message, isError = false) {
  if (!el.status) return;
  el.status.textContent = message;
  el.status.classList.toggle("bad", Boolean(isError));
  el.status.classList.toggle("good", !isError);
}

function normalizeExt(value) {
  return String(value || "").trim().toLowerCase().replace(/^\./, "").replace(/[^a-z0-9]/g, "");
}

function updateSwitchElement(wrapper, input, on) {
  if (input) input.checked = Boolean(on);
  if (wrapper) wrapper.setAttribute("data-on", on ? "true" : "false");
}

function bindSwitch(wrapper, input) {
  const apply = (on) => updateSwitchElement(wrapper, input, on);
  wrapper?.addEventListener("click", () => apply(!input.checked));
  input?.addEventListener("change", () => apply(input.checked));
}

function renderFileTags() {
  if (!el.extTags) return;
  el.extTags.innerHTML = state.fileTypes.map((ext) => (
    `<span class="tag">.${ext}<button type="button" data-ext="${ext}" aria-label="Remove ${ext}">✕</button></span>`
  )).join("");

  el.extTags.querySelectorAll("button[data-ext]").forEach((button) => {
    button.addEventListener("click", () => {
      const ext = button.getAttribute("data-ext") || "";
      state.fileTypes = state.fileTypes.filter((v) => v !== ext);
      renderFileTags();
    });
  });
}

function readFormIntoState() {
  state.settings.autoCaptureDownloads = Boolean(el.autoCapture?.checked);
  state.settings.minFileSizeKb = Math.max(0, Number(el.minFileSizeKb?.value || 0));
  state.settings.showInlineButtons = Boolean(el.inlineButtons?.checked);
  state.settings.videoStreamDetection = Boolean(el.streamDetect?.checked);
  state.settings.showUncertainLinks = Boolean(el.uncertainLinks?.checked);
  state.settings.scorerDebugMode = Boolean(el.scorerDebugMode?.checked);
  state.settings.downloadScoreThreshold = Math.max(40, Math.min(80, Number(el.scoreThreshold?.value || 60)));
  state.settings.defaultSaveCategory = String(el.defaultCategory?.value || "Auto");
  state.settings.fileTypes = [...state.fileTypes];
}

function renderStateToForm() {
  updateSwitchElement(el.autoCaptureSwitch, el.autoCapture, state.settings.autoCaptureDownloads);
  if (el.minFileSizeKb) el.minFileSizeKb.value = String(state.settings.minFileSizeKb || 0);

  updateSwitchElement(el.inlineSwitch, el.inlineButtons, state.settings.showInlineButtons !== false);
  updateSwitchElement(el.streamSwitch, el.streamDetect, state.settings.videoStreamDetection !== false);
  updateSwitchElement(el.uncertainSwitch, el.uncertainLinks, state.settings.showUncertainLinks === true);
  updateSwitchElement(el.scorerDebugSwitch, el.scorerDebugMode, state.settings.scorerDebugMode === true);

  const threshold = Math.max(40, Math.min(80, Number(state.settings.downloadScoreThreshold || 60)));
  if (el.scoreThreshold) el.scoreThreshold.value = String(threshold);
  if (el.scoreThresholdValue) el.scoreThresholdValue.textContent = String(threshold);

  if (el.defaultCategory) el.defaultCategory.value = String(state.settings.defaultSaveCategory || "Auto");
  renderFileTags();
}

async function loadInitialState() {
  state.settings = await readSettings();
  const { cookieOrigins = [] } = await chrome.storage.local.get("cookieOrigins");
  el.origins.value = cookieOrigins.join("\n");
  state.fileTypes = Array.from(new Set(state.settings.fileTypes.map(normalizeExt).filter(Boolean)));
  renderStateToForm();
}

async function saveAll() {
  readFormIntoState();
  const origins = new Set();
  const grants = new Set();
  for (const raw of el.origins.value.split(/\s+/).filter(Boolean)) {
    const url = webURL(raw);
    if (!url || url.pathname !== "/" || url.search || raw.includes("*") || raw.includes("#")) {
      return setStatus("Enter exact site origins without paths or wildcards.", true);
    }
    origins.add(url.origin);
    grants.add(url.protocol + "//" + url.hostname + "/*");
  }
  if (origins.size) {
    const granted = await chrome.permissions.request({ permissions: ["cookies"], origins: [...grants] });
    if (!granted) return setStatus("Site permission declined. Settings unchanged.", true);
  }
  await chrome.storage.local.set({ cookieOrigins: [...origins] });
  if (!origins.size) await chrome.permissions.remove({ permissions: ["cookies"] });
  await chrome.storage.sync.set({ settings: state.settings });
  setStatus("Settings saved.");
}

async function checkConnection() {
  const reply = await chrome.runtime.sendMessage({ type: "pingBridge" });
  setStatus(reply.ok ? "Spoolix is connected." : reply.error, !reply.ok);
}

function bindTabNavigation() {
  const navButtons = Array.from(document.querySelectorAll("#sidebarNav button[data-tab]"));
  const sections = Array.from(document.querySelectorAll(".section"));

  const activate = (tab) => {
    navButtons.forEach((btn) => btn.classList.toggle("active", btn.dataset.tab === tab));
    sections.forEach((section) => {
      section.classList.toggle("active", section.id === `tab-${tab}`);
    });
  };

  navButtons.forEach((button) => {
    button.addEventListener("click", () => activate(button.dataset.tab || "general"));
  });
}

function bindEvents() {
  bindSwitch(el.autoCaptureSwitch, el.autoCapture);
  bindSwitch(el.inlineSwitch, el.inlineButtons);
  bindSwitch(el.streamSwitch, el.streamDetect);
  bindSwitch(el.uncertainSwitch, el.uncertainLinks);
  bindSwitch(el.scorerDebugSwitch, el.scorerDebugMode);

  el.scoreThreshold?.addEventListener("input", () => {
    const value = Math.max(40, Math.min(80, Number(el.scoreThreshold?.value || 60)));
    if (el.scoreThresholdValue) {
      el.scoreThresholdValue.textContent = String(value);
    }
  });

  el.addExt?.addEventListener("click", () => {
    const ext = normalizeExt(el.newExt?.value || "");
    if (!ext) return;
    if (!state.fileTypes.includes(ext)) {
      state.fileTypes.push(ext);
      state.fileTypes.sort();
      renderFileTags();
    }
    if (el.newExt) el.newExt.value = "";
  });

  el.newExt?.addEventListener("keydown", (event) => {
    if (event.key === "Enter") {
      event.preventDefault();
      el.addExt?.click();
    }
  });

  el.saveAll?.addEventListener("click", () => { saveAll().catch((err) => setStatus(err?.message || "Save failed", true)); });
  document.getElementById("check").addEventListener("click", () =>
    checkConnection().catch(() => setStatus("Spoolix is unavailable.", true)));
}

bindTabNavigation();
bindEvents();
loadInitialState().catch(() => setStatus("Could not load settings.", true));
