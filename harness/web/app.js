"use strict";
const $ = (id) => document.getElementById(id);
const activeStates = new Set(["queued", "running", "stopping"]);
let config, current = null, cursor = 0, busy = false, polling = false, reschedule = false, outputText = "";

async function api(path, options = {}) {
  const response = await fetch(path, { ...options, headers: { "X-Thor-Token": config?.token || "", ...(options.body ? { "Content-Type": "application/json" } : {}), ...options.headers } });
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || `Local server returned ${response.status}`);
  return data;
}
function message(text = "") { $("message").textContent = text; $("message").hidden = !text; }
function selectedModel() { return $("model-choice").value === "custom" ? $("model").value.trim() : $("model-choice").value; }
function showModelChoice() {
  const custom = $("model-choice").value === "custom";
  $("custom-model").hidden = !custom;
  $("model").required = custom;
  $("model").disabled = !custom;
  $("model-id").textContent = custom ? "Enter any tool-capable OpenRouter model ID." : selectedModel();
}
function updateButtons() {
  $("start").disabled = busy || !config?.api_key_configured || !$("allow-edits").checked || !$("request").value.trim();
  $("run-tests").disabled = busy || !config;
  $("check-tools").disabled = busy || !config;
  $("use-demo").disabled = busy || !config;
  $("stop").disabled = !busy || current?.state === "stopping";
  $("stop").textContent = current?.state === "stopping" ? "Stopping after current operation…" : "Stop after current operation";
}
function payload(action) {
  if (action === "doctor") return { action };
  const data = { action, workspace: $("workspace").value.trim(), file: $("file").value.trim(), test_timeout: Number($("test-timeout").value) };
  if (action === "agent") Object.assign(data, { model: selectedModel(), request: $("request").value,
    max_calls: Number($("max-calls").value), max_tokens: Number($("max-tokens").value), timeout: Number($("timeout").value),
    allow_edits: $("allow-edits").checked, semantic_search: $("semantic").checked, export_respan: $("respan").checked });
  return data;
}
function elapsed(seconds) { const n = Math.floor(seconds); return `${Math.floor(n / 60).toString().padStart(2, "0")}:${(n % 60).toString().padStart(2, "0")}`; }
function outcome(job) {
  const summary = job.summary || {};
  if (job.state === "answered") return "The model answered without changing files or running tests. Its response is in Live output; this is not a test result.";
  if (job.state === "stopped") return "Stopped by request. See the output for actions completed before the stop.";
  if (job.state === "limit") return (summary.verification === "PASS" || summary.tests === "PASS")
    ? "The call limit was reached after tests passed. Review the changes and expected behavior."
    : "The call limit was reached before the task was fully verified. See the final test result and output.";
  if (job.state === "failed") {
    if (summary.verification === "FAIL" || summary.tests === "FAIL") return "The visible test suite failed. The output lists the failing tests; this is not a model rating.";
    if (summary.stop_reason === "required search not completed") return "The model did not perform the search required by this earlier run. No tests failed; they were not run.";
    if (summary.error) return `The run stopped: ${summary.error}`;
    return "The command reported an error. Test verification is separate; inspect the final output for the reason.";
  }
  return "";
}
function render(job) {
  current = job;
  busy = activeStates.has(job.state);
  const labels = { queued: "Queued", running: "Running", stopping: "Stopping", stopped: "Stopped", finished: "Finished", answered: "Answered", failed: "Failed", limit: "Limit reached" };
  $("run-state").textContent = labels[job.state] || job.state;
  $("run-state").className = `state ${job.state}`;
  $("terminal-label").textContent = job.action === "agent" ? job.model : job.action === "test" ? "unittest · isolated Docker" : "Local dependency check";
  $("elapsed").textContent = elapsed(job.elapsed_seconds);
  const summary = job.summary || {};
  const rawTests = summary.verification || summary.tests || "NOT RUN";
  const tests = rawTests === "NOT RUN" ? "Not run" : rawTests;
  $("metric-tests").textContent = tests;
  $("metric-tests").className = tests === "PASS" ? "good" : tests === "FAIL" || tests === "UNVERIFIED" ? "bad" : "";
  $("metric-calls").textContent = summary.calls || "—";
  $("metric-cost").textContent = summary.cost || "—";
  $("run-detail").textContent = busy ? "Output updates live. Stop finishes the current operation first." : summary.trace ? `Trace: ${summary.trace}` : `Exit ${job.exit_code ?? "—"} · output saved locally`;
  $("run-detail").title = job.log_path || "";
  $("result-explanation").textContent = outcome(job);
  $("result-explanation").hidden = !outcome(job);
  updateButtons();
}
function append(events, truncated) {
  if (!events.length) return;
  const panel = $("output");
  const nearBottom = panel.scrollHeight - panel.scrollTop - panel.clientHeight < 45;
  if (truncated && !outputText) outputText = "[Showing the retained output tail. The local log contains earlier output.]\n";
  outputText = (outputText + events.map((e) => e.text).join("")).slice(-1024 * 1024);
  panel.textContent = outputText; // Tool/model output is text, never executable HTML.
  panel.hidden = false;
  $("empty-output").hidden = true;
  if (nearBottom) panel.scrollTop = panel.scrollHeight;
}
async function recent() {
  const { runs } = await api("/api/runs");
  $("recent-section").hidden = !runs.length;
  $("recent-runs").replaceChildren();
  for (const job of runs.slice(0, 5)) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = `recent-row${job.id === current?.id ? " active" : ""}`;
    const name = document.createElement("span"), status = document.createElement("span");
    name.textContent = `${job.action === "agent" ? job.model : job.action === "test" ? "Unit tests" : "Setup check"} · ${new Date(job.started * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}`;
    status.textContent = job.state;
    button.append(name, status);
    button.addEventListener("click", () => { if (!busy) select(job); });
    $("recent-runs").append(button);
  }
  return runs;
}
function select(job) { current = job; cursor = 0; outputText = ""; $("output").textContent = ""; render(job); reschedule = true; poll(); }
async function poll() {
  if (polling || !current) return;
  polling = true;
  reschedule = false;
  let delay = 400;
  try {
    const id = current.id;
    const job = await api(`/api/runs/${id}?after=${cursor}`);
    if (current?.id !== id) return;
    append(job.events, job.truncated); cursor = job.cursor; render(job);
    if (!busy) await recent();
  } catch (error) { delay = 2000; message(`${error.message}. If the terminal was closed, restart the local UI.`); }
  finally { polling = false; if (busy || reschedule) setTimeout(poll, delay); }
}
async function start(action) {
  if (busy) return;
  message();
  busy = true; updateButtons();
  try { const job = await api("/api/runs", { method: "POST", body: JSON.stringify(payload(action)) }); select(job); await recent(); }
  catch (error) { busy = false; updateButtons(); message(error.message); }
}
$("run-form").addEventListener("submit", (event) => { event.preventDefault(); start("agent"); });
$("run-tests").addEventListener("click", () => start("test"));
$("check-tools").addEventListener("click", () => start("doctor"));
$("use-demo").addEventListener("click", () => { $("workspace").value = config.workspace; });
$("request").addEventListener("input", () => { $("request-count").textContent = `${$("request").value.length.toLocaleString()} characters`; updateButtons(); });
$("allow-edits").addEventListener("change", updateButtons);
$("model-choice").addEventListener("change", showModelChoice);
$("stop").addEventListener("click", async () => {
  if (!current || !busy) return;
  try { render(await api(`/api/runs/${current.id}/stop`, { method: "POST", body: "{}" })); }
  catch (error) { message(error.message); }
});
$("copy-output").addEventListener("click", async () => {
  try { await navigator.clipboard.writeText(outputText); $("copy-output").textContent = "Copied"; setTimeout(() => { $("copy-output").textContent = "Copy output"; }, 1500); }
  catch { message("Select the output text to copy it from your browser."); }
});
async function init() {
  try {
    config = await api("/api/config");
    $("workspace").value = config.workspace;
    const preset = [...$("model-choice").options].some((option) => option.value === config.model);
    $("model-choice").value = preset ? config.model : "custom";
    $("model").value = preset ? "" : config.model;
    showModelChoice();
    $("version").textContent = `Thor ${config.version}`; $("respan").checked = config.respan_configured;
    const statuses = { "OpenRouter key": config.api_key_configured, "Respan key": config.respan_configured, ...config.tools };
    $("setup-status").replaceChildren();
    for (const [name, ready] of Object.entries(statuses)) {
      const row = document.createElement("div"), label = document.createElement("span"), value = document.createElement("span");
      row.className = "setup-row"; label.textContent = name; value.textContent = ready ? "Ready" : "Not set"; value.className = `setup-value${ready ? "" : " missing"}`; row.append(label, value); $("setup-status").append(row);
    }
    if (!config.api_key_configured) message("Add OPENROUTER_API_KEY to your local .env and reload. Setup checks and tests are available without a key.");
    updateButtons();
    const runs = await recent();
    if (runs.length) select(runs.find((r) => activeStates.has(r.state)) || runs[0]);
  } catch (error) { message(error.message); $("connection").textContent = "Server unavailable"; }
}
init();
