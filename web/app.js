const element = id => document.getElementById(id);
const stages = [...document.querySelectorAll(".stage")];
const label = {
  pending: "Pending", running: "Running", pass: "Passed", fail: "Failed",
  blocked: "Blocked", error: "Error", interrupted: "Interrupted",
};
const dateFormat = new Intl.DateTimeFormat(undefined, {
  month: "short", day: "numeric", hour: "2-digit", minute: "2-digit",
});

let activeRun = null;
let selectedId = null;
let selectedRole = "Planner";
let followLatestStage = true;
let submitting = false;
let historyKey = "";
let latestRuns = [];
let previousAnnouncement = "";

function setBadge(badge, status) {
  badge.dataset.status = status;
  badge.textContent = label[status];
}

function setFeedback(text) {
  element("feedback").textContent = text;
  element("feedback").hidden = !text;
}

function renderControls() {
  const live = element("mode").value === "live";
  const busy = submitting || latestRuns.some(run => run.status === "running");
  element("demo-fields").hidden = live;
  element("live-fields").hidden = !live;
  element("task").required = live;
  element("start").firstChild.textContent = busy ? "Run in progress " : live ? "Start live run " : "Run demo ";
  element("start").disabled = busy;
}

function activateRun(id, run = null) {
  if (selectedId !== id) {
    selectedRole = "Planner";
    followLatestStage = true;
  }
  selectedId = id;
  activeRun = run;
}

function renderHistory() {
  const key = JSON.stringify([latestRuns, selectedId]);
  if (key === historyKey) return;
  historyKey = key;
  const focusedId = document.activeElement?.dataset?.id;
  const list = element("history-list");
  list.replaceChildren();
  let restoreFocus;
  for (const run of latestRuns) {
    const item = document.createElement("li");
    const button = document.createElement("button");
    button.type = "button";
    button.className = "history-item";
    button.dataset.id = run.id;
    if (run.id === selectedId) button.setAttribute("aria-current", "true");
    const title = document.createElement("strong");
    title.textContent = run.title;
    const meta = document.createElement("span");
    meta.className = "history-meta";
    const date = document.createElement("time");
    date.dateTime = run.started_at;
    date.textContent = `${run.mode === "demo" ? "Demo" : "Live"} · ${dateFormat.format(new Date(run.started_at))}`;
    const badge = document.createElement("span");
    badge.className = "badge";
    setBadge(badge, run.status);
    meta.append(date, badge);
    button.append(title, meta);
    button.addEventListener("click", () => selectRun(run.id));
    item.append(button);
    list.append(item);
    if (run.id === focusedId) restoreFocus = button;
  }
  restoreFocus?.focus({preventScroll: true});
  element("history-empty").hidden = latestRuns.length > 0;
}

function renderRun() {
  if (!activeRun) return;
  if (followLatestStage) {
    const latest = [...activeRun.stages].reverse().find(stage => stage.status !== "pending");
    if (latest) selectedRole = latest.role;
  }
  element("run-title").textContent = activeRun.title;
  element("run-task").textContent = activeRun.task;
  const state = element("run-state");
  state.hidden = false;
  setBadge(state, activeRun.status);
  const hasVerifier = activeRun.stages.some(stage => stage.role === "Verifier");
  element("stages").classList.toggle("has-verifier", hasVerifier);
  for (const button of stages) {
    const stage = activeRun.stages.find(stage => stage.role === button.dataset.role);
    button.hidden = !stage;
    if (!stage) continue;
    button.setAttribute("aria-pressed", String(stage.role === selectedRole));
    setBadge(button.querySelector(".badge"), stage.status);
  }
  const current = activeRun.stages.find(stage => stage.role === selectedRole);
  element("report-title").textContent = `${current.role} report`;
  element("stage-time").textContent = current.elapsed_ms ? `${(current.elapsed_ms / 1000).toFixed(2)} s` : "";
  element("report-body").textContent = current.summary || (
    current.status === "running" ? "This stage is running." : "This stage has no report yet."
  );
  const finished = activeRun.finished_at;
  element("run-error").textContent = activeRun.error || "";
  element("run-error").hidden = !activeRun.error;
  const saved = [activeRun.worktree ? `Saved worktree · ${activeRun.worktree}` : "", activeRun.patch_note]
    .filter(Boolean).join("\n");
  element("worktree").textContent = saved;
  element("worktree").hidden = !saved;
  element("patch").hidden = !activeRun.has_patch;
  if (activeRun.has_patch) element("patch").href = `/api/runs/${activeRun.id}/patch`;
  element("run-footer").hidden = !finished;
  if (finished) {
    const seconds = (new Date(finished) - new Date(activeRun.started_at)) / 1000;
    element("elapsed").textContent = `Total duration · ${seconds.toFixed(2)} s`;
    element("download").href = `/api/runs/${activeRun.id}/report`;
  }
  const announcement = `${activeRun.id}:${activeRun.status}:${activeRun.stages.map(stage => stage.status).join(",")}`;
  if (announcement !== previousAnnouncement) {
    previousAnnouncement = announcement;
    const running = activeRun.stages.find(stage => stage.status === "running");
    element("announcement").textContent = running ? `${running.role} is running.` : `Run ${label[activeRun.status].toLowerCase()}.`;
  }
}

async function request(path, options) {
  const response = await fetch(path, options);
  const body = await response.json();
  if (!response.ok) throw new Error(body.error || "The request failed.");
  return body;
}

async function loadRun(id) {
  const run = await request(`/api/runs/${id}`);
  if (id !== selectedId) return;
  activeRun = run;
  renderRun();
}

async function selectRun(id) {
  setFeedback("");
  activateRun(id);
  renderHistory();
  try {
    await loadRun(id);
  } catch (error) {
    setFeedback(error.message);
  }
}

async function refresh() {
  const {runs, live_enabled} = await request("/api/runs");
  latestRuns = runs;
  if (live_enabled && element("mode-label").hidden) element("mode").value = "live";
  element("mode-label").hidden = !live_enabled;
  if (!selectedId && runs.length) activateRun(runs[0].id);
  renderHistory();
  renderControls();
  if (selectedId && (!activeRun || activeRun.status === "running")) {
    await loadRun(selectedId);
  }
}

async function poll() {
  try {
    await refresh();
  } catch (error) {
    setFeedback(error.message);
  }
  const running = submitting || latestRuns.some(run => run.status === "running");
  window.setTimeout(poll, running ? 350 : 1700);
}

element("mode").addEventListener("change", renderControls);
element("run-form").addEventListener("submit", async event => {
  event.preventDefault();
  setFeedback("");
  submitting = true;
  renderControls();
  try {
    const {id} = await request("/api/runs", {
      method: "POST",
      headers: {"Content-Type": "application/json", "X-Crew-Request": "dashboard"},
      body: JSON.stringify({
        mode: element("mode").value,
        scenario: element("scenario").value,
        task: element("task").value,
      }),
    });
    activateRun(id);
    await refresh();
  } catch (error) {
    setFeedback(error.message);
  } finally {
    submitting = false;
    renderControls();
  }
});

for (const button of stages) {
  button.addEventListener("click", () => {
    if (!activeRun) return;
    followLatestStage = false;
    selectedRole = button.dataset.role;
    renderRun();
  });
}
poll();
