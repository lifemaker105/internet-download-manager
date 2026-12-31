const el = id => document.getElementById(id);
const msg = (type, data = {}) => chrome.runtime.sendMessage({ type, ...data });
const feedback = text => { el("feedback").textContent = text; };

function bind(id, action) {
  const button = el(id);
  button.addEventListener("click", async () => {
    button.disabled = true;
    try {
      await action();
    } catch {
      feedback("Spoolix is unavailable. Check the desktop connection.");
    } finally {
      button.disabled = false;
    }
  });
}

let active = [];
let refreshing = false;
async function command(job, action) {
  const response = await msg("queueAction", { id: job.id, action });
  if (!response.ok) feedback(response.error);
}

function row(job) {
  const article = document.createElement("article");
  article.className = "item";
  const top = document.createElement("div");
  top.className = "item-top";
  const name = document.createElement("span");
  name.className = "name";
  name.title = name.textContent = job.filename;
  const controls = document.createElement("div");
  controls.className = "actions";
  const commands = { downloading: ["pause", "cancel"], paused: ["resume"], failed: ["retry"] };
  for (const action of commands[job.status] || []) {
    const button = document.createElement("button");
    button.className = "action";
    button.title = action;
    button.setAttribute("aria-label", action);
    button.textContent = { pause: "❚❚", resume: "▶", cancel: "✕", retry: "↻" }[action];
    button.addEventListener("click", async () => {
      button.disabled = true;
      await command(job, action);
      await refresh();
    });
    controls.append(button);
  }
  top.append(name, controls);
  const meta = document.createElement("div");
  meta.className = "meta";
  meta.textContent = job.error || job.status;
  article.append(top, meta);
  return article;
}

async function refresh() {
  if (refreshing) return;
  refreshing = true;
  try {
    const response = await msg("queueGet");
    el("statusDot").className = response.ok ? "dot good" : "dot bad";
    el("statusText").textContent = response.ok ? "Connected" : "Spoolix offline";
    active = (response.data?.downloads || []).filter(
      job => !["completed", "cancelled"].includes(job.status));
    const list = el("activeList");
    list.replaceChildren(...active.map(row));
    if (!response.ok) list.textContent = response.error;
    else if (!active.length) list.textContent = "No active downloads";
    el("pauseAll").disabled = !active.some(j => j.status === "downloading");
    el("resumeAll").disabled = !active.some(j => j.status === "paused");
    const state = await msg("getCaptureBlockingStatus");
    const paused = state.mode === "paused";
    el("captureStateTitle").textContent = "Auto-capture " + state.mode;
    el("captureStateDetail").textContent = response.ok
      ? "File types are managed in settings." : "Browser downloads stay in the browser.";
    el("toggleCapturePause").disabled = state.mode === "disabled";
    el("toggleCapturePause").textContent = paused ? "Resume capture" : "Pause capture for 5 min";
  } finally {
    refreshing = false;
  }
}

bind("openOptions", () => chrome.runtime.openOptionsPage());
bind("scanBatch", async () => {
  const response = await msg("batchDownload");
  feedback((response.added || 0) + " added. " + (response.error || ""));
  await refresh();
});
bind("toggleCapturePause", async () => {
  await msg("toggleCapturePause");
  await refresh();
});
for (const [id, status, action] of [["pauseAll", "downloading", "pause"], ["resumeAll", "paused", "resume"]]) {
  bind(id, async () => {
    for (const job of active.filter(j => j.status === status)) await command(job, action);
    await refresh();
  });
}
msg("scanActiveTab").then(response => {
  el("detectedCount").textContent = String(response.items?.length || 0);
  el("scanBatch").disabled = !response.items?.length;
});
refresh();
setInterval(refresh, 3000);
