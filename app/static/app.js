const state = {
  user: null,
  config: null,
  tab: "dashboard",
  dashboard: null,
  aws: [],
  cloudflare: [],
  notifications: [],
  probes: [],
  lastProbeToken: null,
};

const tabs = [
  ["dashboard", "layout-dashboard", "Dashboard"],
  ["tasks", "activity", "Tasks"],
  ["aws", "server", "AWS"],
  ["cloudflare", "cloud", "Cloudflare"],
  ["probes", "radio-tower", "Probes"],
  ["notifications", "bell", "Notify"],
  ["logs", "scroll-text", "Logs"],
  ["emergency", "shield-alert", "Emergency"],
];

function qs(selector, root = document) {
  return root.querySelector(selector);
}

function escapeHtml(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#039;");
}

function icon(name) {
  return `<i data-lucide="${name}" aria-hidden="true"></i>`;
}

function toast(message) {
  const el = qs("#toast");
  el.textContent = message;
  el.hidden = false;
  clearTimeout(window.__toastTimer);
  window.__toastTimer = setTimeout(() => (el.hidden = true), 3800);
}

async function api(path, options = {}) {
  const headers = options.headers || {};
  if (options.body && !(options.body instanceof FormData)) {
    headers["Content-Type"] = "application/json";
  }
  const response = await fetch(path, { ...options, headers });
  if (response.status === 401) {
    state.user = null;
    renderLogin();
    throw new Error("Unauthorized");
  }
  const text = await response.text();
  const data = text ? JSON.parse(text) : {};
  if (!response.ok) {
    throw new Error(data.detail || data.message || response.statusText);
  }
  return data;
}

async function init() {
  try {
    const session = await api("/api/session");
    state.user = session.user;
    await refreshAll();
    renderShell();
  } catch {
    renderLogin();
  }
}

async function refreshAll() {
  const [config, dashboard, aws, cloudflare, notifications, probes] = await Promise.all([
    api("/api/config"),
    api("/api/dashboard"),
    api("/api/aws/accounts"),
    api("/api/cloudflare/accounts"),
    api("/api/notifications"),
    api("/api/probes"),
  ]);
  state.config = config;
  state.dashboard = dashboard;
  state.aws = aws;
  state.cloudflare = cloudflare;
  state.notifications = notifications;
  state.probes = probes;
}

function renderLogin() {
  qs("#app").innerHTML = `
    <main class="login">
      <form class="login-panel" id="loginForm">
        <div class="brand">${icon("zap")}<span>Lightsail Auto IP</span></div>
        <div class="grid">
          <label>Username<input name="username" value="admin" autocomplete="username" /></label>
          <label>Password<input name="password" type="password" autocomplete="current-password" /></label>
          <button class="primary" type="submit">${icon("log-in")}Login</button>
        </div>
      </form>
    </main>
  `;
  qs("#loginForm").addEventListener("submit", async (event) => {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    try {
      const result = await api("/api/login", {
        method: "POST",
        body: JSON.stringify(Object.fromEntries(form.entries())),
      });
      state.user = result.user;
      await refreshAll();
      renderShell();
    } catch (error) {
      toast(error.message);
    }
  });
  refreshIcons();
}

function renderShell() {
  const active = tabs.find((tab) => tab[0] === state.tab) || tabs[0];
  qs("#app").innerHTML = `
    <div class="shell">
      <aside class="sidebar">
        <div class="brand">${icon("zap")}<span>Lightsail Auto IP</span></div>
        <nav class="nav">
          ${tabs.map(([id, ico, label]) => `<button class="${id === state.tab ? "active" : ""}" data-tab="${id}">${icon(ico)}${label}</button>`).join("")}
        </nav>
      </aside>
      <main class="main">
        <header class="topbar">
          <div class="page-title">
            <h1>${active[2]}</h1>
            <div class="toolbar">
              ${state.config?.rotation_dry_run ? `<span class="pill dry">${icon("flask-conical")}Dry run</span>` : `<span class="pill">${icon("power")}Live rotation</span>`}
              <span class="pill">${icon("user")} ${escapeHtml(state.user?.username || "")}</span>
            </div>
          </div>
          <div class="toolbar">
            <button id="refreshBtn">${icon("refresh-cw")}Refresh</button>
            <button id="logoutBtn" class="ghost">${icon("log-out")}Logout</button>
          </div>
        </header>
        <section id="view"></section>
      </main>
    </div>
  `;

  document.querySelectorAll("[data-tab]").forEach((button) => {
    button.addEventListener("click", () => {
      state.tab = button.dataset.tab;
      renderShell();
    });
  });
  qs("#refreshBtn").addEventListener("click", async () => {
    await reloadAndRender();
    toast("Refreshed");
  });
  qs("#logoutBtn").addEventListener("click", async () => {
    await api("/api/logout", { method: "POST" });
    state.user = null;
    renderLogin();
  });
  renderView();
  refreshIcons();
}

function renderView() {
  const root = qs("#view");
  if (state.tab === "dashboard") renderDashboard(root);
  if (state.tab === "tasks") renderTasks(root);
  if (state.tab === "aws") renderAws(root);
  if (state.tab === "cloudflare") renderCloudflare(root);
  if (state.tab === "probes") renderProbes(root);
  if (state.tab === "notifications") renderNotifications(root);
  if (state.tab === "logs") renderLogs(root);
  if (state.tab === "emergency") renderEmergency(root);
  refreshIcons();
}

function renderDashboard(root) {
  const summary = state.dashboard?.summary || {};
  root.innerHTML = `
    <div class="grid metrics">
      ${metricCard("monitor", "Total", summary.total || 0)}
      ${metricCard("check-circle-2", "Healthy", summary.healthy || 0)}
      ${metricCard("alert-triangle", "Warning", summary.warning || 0)}
      ${metricCard("circle-x", "Critical", summary.critical || 0)}
      ${metricCard("gauge", "Avg latency", summary.avg_latency ? `${Number(summary.avg_latency).toFixed(0)} ms` : "-")}
    </div>
    <div class="grid two" style="margin-top:14px">
      <section class="panel">
        <div class="section-head"><h2>Latency and loss</h2><span class="muted">last ${state.dashboard?.samples?.length || 0} samples</span></div>
        <div class="canvas-wrap"><canvas id="historyChart"></canvas></div>
      </section>
      <section class="panel">
        <div class="section-head"><h2>Recent logs</h2><button data-open-tab="logs">${icon("external-link")}Open</button></div>
        ${renderLogList((state.dashboard?.logs || []).slice(0, 8))}
      </section>
    </div>
    <section class="panel" style="margin-top:14px">
      <div class="section-head"><h2>Status cards</h2><button data-open-tab="tasks">${icon("settings")}Manage</button></div>
      ${renderTaskCards(state.dashboard?.tasks || [])}
    </section>
  `;
  bindOpenTabs();
  drawHistoryChart(state.dashboard?.samples || [], state.dashboard?.tasks || []);
}

function metricCard(ico, label, value) {
  return `
    <div class="card metric">
      <span class="icon-wrap">${icon(ico)}</span>
      <span class="muted">${label}</span>
      <strong>${escapeHtml(value)}</strong>
    </div>
  `;
}

function renderTaskCards(tasks) {
  if (!tasks.length) return `<div class="empty">No monitor tasks</div>`;
  return `
    <div class="grid three">
      ${tasks.map((task) => `
        <article class="card">
          <div class="section-head">
            <h2>${escapeHtml(task.name)}</h2>
            ${statusBadge(task.status)}
          </div>
          <div class="grid">
            <span class="muted">${escapeHtml(task.protocol)} ${escapeHtml(task.target_host)}:${task.target_port}</span>
            <span>Latency: ${task.last_latency_ms == null ? "-" : Number(task.last_latency_ms).toFixed(1) + " ms"}</span>
            <span>Loss: ${task.last_loss_percent == null ? "-" : Number(task.last_loss_percent).toFixed(1) + "%"}</span>
            <span class="muted">Failures ${task.consecutive_failures} / ${task.failure_threshold}</span>
          </div>
        </article>
      `).join("")}
    </div>
  `;
}

function renderTasks(root) {
  root.innerHTML = `
    <section class="panel">
      <div class="section-head"><h2>Monitor task</h2></div>
      <form id="taskForm" class="form-grid">
        <label>Name<input name="name" required /></label>
        <label>Host<input name="target_host" required /></label>
        <label>Port<input name="target_port" type="number" value="443" min="1" max="65535" /></label>
        <label>Protocol<select name="protocol"><option>tcp</option><option>https</option><option>http</option></select></label>
        <label>Path<input name="path" value="/" /></label>
        <label>AWS account<select name="aws_account_id"><option value="">None</option>${options(state.aws, "id", "name")}</select></label>
        <label>Region<input name="lightsail_region" /></label>
        <label>Instance<input name="instance_name" /></label>
        <label>Rotation<select name="rotation_mode"><option value="static_ip">static_ip</option><option value="reboot">reboot</option></select></label>
        <label>Cloudflare<select name="cloudflare_account_id"><option value="">None</option>${options(state.cloudflare, "id", "name")}</select></label>
        <label>Zone ID<input name="cf_zone_id" /></label>
        <label>Record ID<input name="cf_record_id" /></label>
        <label>Record name<input name="cf_record_name" /></label>
        <label>Interval<input name="interval_seconds" type="number" value="60" min="10" /></label>
        <label>Timeout<input name="timeout_seconds" type="number" value="5" min="1" /></label>
        <label>Packets<input name="packet_count" type="number" value="3" min="1" max="10" /></label>
        <label>Loss threshold %<input name="loss_threshold" type="number" value="60" min="0" max="100" /></label>
        <label>Latency threshold ms<input name="latency_threshold_ms" type="number" value="1000" min="1" /></label>
        <label>Failure threshold<input name="failure_threshold" type="number" value="3" min="1" /></label>
        <label>Recovery threshold<input name="recovery_threshold" type="number" value="2" min="1" /></label>
        <label class="checkbox"><input name="auto_rotate_enabled" type="checkbox" />Auto rotate</label>
        <label class="checkbox"><input name="dns_sync_enabled" type="checkbox" />Sync DNS</label>
        <label class="checkbox"><input name="enabled" type="checkbox" checked />Enabled</label>
        <button class="primary" type="submit">${icon("plus")}Create</button>
      </form>
    </section>
    <section class="panel" style="margin-top:14px">
      <div class="section-head"><h2>Tasks</h2></div>
      ${taskTable(state.dashboard?.tasks || [])}
    </section>
  `;
  qs("#taskForm").addEventListener("submit", submitTask);
  bindTaskActions();
}

function taskTable(tasks) {
  if (!tasks.length) return `<div class="empty">No monitor tasks</div>`;
  return `
    <div class="table-wrap">
      <table>
        <thead><tr><th>Name</th><th>Status</th><th>Target</th><th>AWS</th><th>DNS</th><th>Latency</th><th>Loss</th><th>Actions</th></tr></thead>
        <tbody>
          ${tasks.map((task) => `
            <tr>
              <td><strong>${escapeHtml(task.name)}</strong><br><span class="muted">${escapeHtml(task.instance_name || "")}</span></td>
              <td>${statusBadge(task.status)}<br><span class="muted">${task.enabled ? "enabled" : "paused"}</span></td>
              <td>${escapeHtml(task.protocol)} ${escapeHtml(task.target_host)}:${task.target_port}</td>
              <td>${escapeHtml(task.aws_account_name || "-")}<br><span class="muted">${escapeHtml(task.lightsail_region || "")}</span></td>
              <td>${escapeHtml(task.cloudflare_account_name || "-")}<br><span class="muted">${escapeHtml(task.cf_record_name || "")}</span></td>
              <td>${task.last_latency_ms == null ? "-" : Number(task.last_latency_ms).toFixed(1) + " ms"}</td>
              <td>${task.last_loss_percent == null ? "-" : Number(task.last_loss_percent).toFixed(1) + "%"}</td>
              <td><div class="toolbar">
                <button class="icon" title="${task.enabled ? "Pause" : "Resume"}" data-task="${task.id}" data-action="${task.enabled ? "pause" : "resume"}">${icon(task.enabled ? "pause" : "play")}</button>
                <button class="icon" title="Rotate now" data-task="${task.id}" data-action="rotate">${icon("rotate-cw")}</button>
                <button class="icon" title="Sync DNS" data-task="${task.id}" data-action="sync-dns">${icon("cloud-cog")}</button>
                <button class="icon danger" title="Delete" data-task="${task.id}" data-action="delete">${icon("trash-2")}</button>
              </div></td>
            </tr>
          `).join("")}
        </tbody>
      </table>
    </div>
  `;
}

async function submitTask(event) {
  event.preventDefault();
  const form = event.currentTarget;
  const data = formPayload(form, ["auto_rotate_enabled", "dns_sync_enabled", "enabled"]);
  numberFields(data, ["target_port", "aws_account_id", "cloudflare_account_id", "interval_seconds", "timeout_seconds", "packet_count", "loss_threshold", "latency_threshold_ms", "failure_threshold", "recovery_threshold"]);
  emptyToNull(data, ["aws_account_id", "cloudflare_account_id", "lightsail_region", "instance_name", "cf_zone_id", "cf_record_id", "cf_record_name"]);
  try {
    await api("/api/tasks", { method: "POST", body: JSON.stringify(data) });
    form.reset();
    await reloadAndRender();
    toast("Task created");
  } catch (error) {
    toast(error.message);
  }
}

function renderAws(root) {
  root.innerHTML = `
    <section class="panel">
      <div class="section-head"><h2>AWS account</h2></div>
      <form id="awsForm" class="form-grid">
        <label>Name<input name="name" required /></label>
        <label>Access key ID<input name="access_key_id" required /></label>
        <label class="wide">Secret access key<input name="secret_access_key" type="password" required /></label>
        <label class="wide">Default regions<input name="default_regions" /></label>
        <label class="checkbox"><input name="enabled" type="checkbox" checked />Enabled</label>
        <button class="primary" type="submit">${icon("plus")}Add</button>
      </form>
    </section>
    <section class="panel" style="margin-top:14px">
      <div class="section-head"><h2>Lightsail discovery</h2></div>
      <form id="discoverForm" class="form-grid">
        <label>AWS account<select name="account_id" required>${options(state.aws, "id", "name")}</select></label>
        <label class="wide">Regions<input name="regions" /></label>
        <button type="submit">${icon("search")}Discover</button>
      </form>
      <div id="discoverResults" style="margin-top:12px"></div>
    </section>
    <section class="panel" style="margin-top:14px">
      <div class="section-head"><h2>Accounts</h2></div>
      ${simpleTable(state.aws, ["name", "access_key_id_masked", "default_regions", "enabled"], "aws")}
    </section>
  `;
  qs("#awsForm").addEventListener("submit", submitAws);
  qs("#discoverForm").addEventListener("submit", submitDiscover);
  bindDeleteButtons("aws", "/api/aws/accounts");
}

async function submitAws(event) {
  event.preventDefault();
  const form = event.currentTarget;
  const data = formPayload(form, ["enabled"]);
  data.default_regions = splitList(data.default_regions);
  try {
    await api("/api/aws/accounts", { method: "POST", body: JSON.stringify(data) });
    form.reset();
    await reloadAndRender();
    toast("AWS account added");
  } catch (error) {
    toast(error.message);
  }
}

async function submitDiscover(event) {
  event.preventDefault();
  const form = new FormData(event.currentTarget);
  const id = form.get("account_id");
  const regions = splitList(form.get("regions"));
  const target = qs("#discoverResults");
  target.innerHTML = `<div class="empty">Scanning</div>`;
  try {
    const result = await api(`/api/aws/accounts/${id}/discover`, { method: "POST", body: JSON.stringify({ regions }) });
    target.innerHTML = discoveredTable(result.instances || []);
  } catch (error) {
    target.innerHTML = `<div class="empty">${escapeHtml(error.message)}</div>`;
  }
}

function discoveredTable(rows) {
  if (!rows.length) return `<div class="empty">No instances found</div>`;
  return `
    <div class="table-wrap">
      <table>
        <thead><tr><th>Region</th><th>Name</th><th>State</th><th>Public IP</th><th>Blueprint</th><th>Bundle</th></tr></thead>
        <tbody>${rows.map((row) => `<tr><td>${escapeHtml(row.region)}</td><td>${escapeHtml(row.name)}</td><td>${escapeHtml(row.state)}</td><td>${escapeHtml(row.public_ip)}</td><td>${escapeHtml(row.blueprint)}</td><td>${escapeHtml(row.bundle)}</td></tr>`).join("")}</tbody>
      </table>
    </div>
  `;
}

function renderCloudflare(root) {
  root.innerHTML = `
    <section class="panel">
      <div class="section-head"><h2>Cloudflare account</h2></div>
      <form id="cfForm" class="form-grid">
        <label>Name<input name="name" required /></label>
        <label class="wide">API token<input name="api_token" type="password" required /></label>
        <label>Account ID<input name="account_id" /></label>
        <label>Default zone ID<input name="default_zone_id" /></label>
        <button class="primary" type="submit">${icon("plus")}Add</button>
      </form>
    </section>
    <section class="panel" style="margin-top:14px">
      <div class="section-head"><h2>Accounts</h2></div>
      ${simpleTable(state.cloudflare, ["name", "account_id", "default_zone_id"], "cloudflare")}
    </section>
  `;
  qs("#cfForm").addEventListener("submit", submitCloudflare);
  bindDeleteButtons("cloudflare", "/api/cloudflare/accounts");
}

async function submitCloudflare(event) {
  event.preventDefault();
  const form = event.currentTarget;
  const data = formPayload(form);
  emptyToNull(data, ["account_id", "default_zone_id"]);
  try {
    await api("/api/cloudflare/accounts", { method: "POST", body: JSON.stringify(data) });
    form.reset();
    await reloadAndRender();
    toast("Cloudflare account added");
  } catch (error) {
    toast(error.message);
  }
}

function renderProbes(root) {
  root.innerHTML = `
    <section class="panel">
      <div class="section-head"><h2>Probe agent</h2></div>
      <form id="probeForm" class="form-grid">
        <label>Name<input name="name" required /></label>
        <label>Region<input name="region" value="cn" required /></label>
        <label class="wide">Endpoint URL<input name="endpoint_url" /></label>
        <label class="checkbox"><input name="enabled" type="checkbox" checked />Enabled</label>
        <button class="primary" type="submit">${icon("plus")}Create</button>
      </form>
      ${state.lastProbeToken ? `<div style="margin-top:12px" class="token-box">${escapeHtml(state.lastProbeToken)}</div>` : ""}
    </section>
    <section class="panel" style="margin-top:14px">
      <div class="section-head"><h2>Probes</h2></div>
      ${simpleTable(state.probes, ["name", "region", "built_in", "enabled", "last_seen_at"], "probe")}
    </section>
  `;
  qs("#probeForm").addEventListener("submit", submitProbe);
  bindDeleteButtons("probe", "/api/probes");
}

async function submitProbe(event) {
  event.preventDefault();
  const form = event.currentTarget;
  const data = formPayload(form, ["enabled"]);
  emptyToNull(data, ["endpoint_url"]);
  try {
    const result = await api("/api/probes", { method: "POST", body: JSON.stringify(data) });
    state.lastProbeToken = result.token;
    form.reset();
    await reloadAndRender();
    toast("Probe token generated");
  } catch (error) {
    toast(error.message);
  }
}

function renderNotifications(root) {
  root.innerHTML = `
    <section class="panel">
      <div class="section-head"><h2>Notification channel</h2></div>
      <form id="notifyForm" class="form-grid">
        <label>Name<input name="name" required /></label>
        <label>Kind<select name="kind"><option value="telegram">telegram</option><option value="webhook">webhook</option></select></label>
        <label class="full">Config JSON<textarea name="config" required>{"url":"https://example.com/webhook"}</textarea></label>
        <label class="checkbox"><input name="enabled" type="checkbox" checked />Enabled</label>
        <button class="primary" type="submit">${icon("plus")}Add</button>
      </form>
    </section>
    <section class="panel" style="margin-top:14px">
      <div class="section-head"><h2>Channels</h2></div>
      ${notificationTable(state.notifications)}
    </section>
  `;
  qs("#notifyForm").addEventListener("submit", submitNotification);
  bindNotificationActions();
}

async function submitNotification(event) {
  event.preventDefault();
  const form = event.currentTarget;
  const data = formPayload(form, ["enabled"]);
  try {
    data.config = JSON.parse(data.config);
    await api("/api/notifications", { method: "POST", body: JSON.stringify(data) });
    form.reset();
    await reloadAndRender();
    toast("Notification channel added");
  } catch (error) {
    toast(error.message);
  }
}

function notificationTable(rows) {
  if (!rows.length) return `<div class="empty">No channels</div>`;
  return `
    <div class="table-wrap">
      <table>
        <thead><tr><th>Name</th><th>Kind</th><th>Enabled</th><th>Config</th><th>Actions</th></tr></thead>
        <tbody>${rows.map((row) => `
          <tr>
            <td>${escapeHtml(row.name)}</td><td>${escapeHtml(row.kind)}</td><td>${row.enabled}</td>
            <td><code>${escapeHtml(JSON.stringify(row.config))}</code></td>
            <td><div class="toolbar"><button class="icon" title="Test" data-notify="${row.id}" data-action="test">${icon("send")}</button><button class="icon danger" title="Delete" data-notify="${row.id}" data-action="delete">${icon("trash-2")}</button></div></td>
          </tr>
        `).join("")}</tbody>
      </table>
    </div>
  `;
}

function renderLogs(root) {
  root.innerHTML = `
    <section class="panel">
      <div class="section-head"><h2>Operation logs</h2><button id="reloadLogs">${icon("refresh-cw")}Reload</button></div>
      <div id="logsBody">${renderLogList(state.dashboard?.logs || [])}</div>
    </section>
  `;
  qs("#reloadLogs").addEventListener("click", async () => {
    const logs = await api("/api/logs?limit=300");
    qs("#logsBody").innerHTML = renderLogList(logs);
    refreshIcons();
  });
}

function renderEmergency(root) {
  const tasks = state.dashboard?.tasks || [];
  root.innerHTML = `
    <section class="panel">
      <div class="section-head"><h2>Manual controls</h2></div>
      <div class="form-grid">
        <label class="wide">Task<select id="emergencyTask">${options(tasks, "id", "name")}</select></label>
        <button id="emPause">${icon("pause")}Pause</button>
        <button id="emResume">${icon("play")}Resume</button>
        <button id="emDns">${icon("cloud-cog")}Sync DNS</button>
        <button id="emRotate" class="danger">${icon("rotate-cw")}Rotate now</button>
      </div>
    </section>
    <section class="panel" style="margin-top:14px">
      <div class="section-head"><h2>Recent rotations</h2></div>
      ${simpleTable(state.dashboard?.rotations || [], ["task_id", "mode", "status", "old_ip", "new_ip", "created_at"], null)}
    </section>
  `;
  bindEmergency();
}

function bindEmergency() {
  const selected = () => qs("#emergencyTask").value;
  qs("#emPause").addEventListener("click", () => taskAction(selected(), "pause"));
  qs("#emResume").addEventListener("click", () => taskAction(selected(), "resume"));
  qs("#emDns").addEventListener("click", () => taskAction(selected(), "sync-dns"));
  qs("#emRotate").addEventListener("click", () => taskAction(selected(), "rotate"));
}

function renderLogList(logs) {
  if (!logs.length) return `<div class="empty">No logs</div>`;
  return `
    <div class="log-list">
      ${logs.map((log) => `
        <article class="log-item ${escapeHtml(log.level)}">
          <strong>${escapeHtml(log.message)}</strong>
          <span class="muted">${escapeHtml(log.created_at)} / ${escapeHtml(log.category)} / ${escapeHtml(log.level)}</span>
        </article>
      `).join("")}
    </div>
  `;
}

function statusBadge(status) {
  return `<span class="status ${escapeHtml(status || "unknown")}">${escapeHtml(status || "unknown")}</span>`;
}

function options(rows, valueKey, labelKey) {
  return (rows || []).map((row) => `<option value="${escapeHtml(row[valueKey])}">${escapeHtml(row[labelKey])}</option>`).join("");
}

function simpleTable(rows, columns, type) {
  if (!rows.length) return `<div class="empty">No records</div>`;
  return `
    <div class="table-wrap">
      <table>
        <thead><tr>${columns.map((col) => `<th>${escapeHtml(col)}</th>`).join("")}${type ? "<th>Actions</th>" : ""}</tr></thead>
        <tbody>
          ${rows.map((row) => `
            <tr>
              ${columns.map((col) => `<td>${escapeHtml(Array.isArray(row[col]) ? row[col].join(", ") : row[col])}</td>`).join("")}
              ${type ? `<td><button class="icon danger" title="Delete" data-type="${type}" data-id="${row.id}">${icon("trash-2")}</button></td>` : ""}
            </tr>
          `).join("")}
        </tbody>
      </table>
    </div>
  `;
}

function formPayload(form, checkboxes = []) {
  const data = Object.fromEntries(new FormData(form).entries());
  for (const name of checkboxes) data[name] = form.elements[name]?.checked || false;
  return data;
}

function numberFields(data, names) {
  for (const name of names) {
    if (data[name] === "" || data[name] == null) continue;
    data[name] = Number(data[name]);
  }
}

function emptyToNull(data, names) {
  for (const name of names) {
    if (data[name] === "") data[name] = null;
  }
}

function splitList(value) {
  return String(value || "")
    .split(",")
    .map((item) => item.trim())
    .filter(Boolean);
}

function bindOpenTabs() {
  document.querySelectorAll("[data-open-tab]").forEach((button) => {
    button.addEventListener("click", () => {
      state.tab = button.dataset.openTab;
      renderShell();
    });
  });
}

function bindTaskActions() {
  document.querySelectorAll("[data-task][data-action]").forEach((button) => {
    button.addEventListener("click", () => taskAction(button.dataset.task, button.dataset.action));
  });
}

async function taskAction(id, action) {
  if (!id) return;
  const method = action === "delete" ? "DELETE" : "POST";
  const path = action === "delete" ? `/api/tasks/${id}` : `/api/tasks/${id}/${action}`;
  try {
    await api(path, { method });
    await reloadAndRender();
    toast("Action completed");
  } catch (error) {
    toast(error.message);
  }
}

function bindDeleteButtons(type, basePath) {
  document.querySelectorAll(`[data-type="${type}"]`).forEach((button) => {
    button.addEventListener("click", async () => {
      try {
        await api(`${basePath}/${button.dataset.id}`, { method: "DELETE" });
        await reloadAndRender();
        toast("Deleted");
      } catch (error) {
        toast(error.message);
      }
    });
  });
}

function bindNotificationActions() {
  document.querySelectorAll("[data-notify]").forEach((button) => {
    button.addEventListener("click", async () => {
      const id = button.dataset.notify;
      const action = button.dataset.action;
      try {
        if (action === "test") {
          await api(`/api/notifications/${id}/test`, { method: "POST" });
        } else {
          await api(`/api/notifications/${id}`, { method: "DELETE" });
        }
        await reloadAndRender();
        toast("Action completed");
      } catch (error) {
        toast(error.message);
      }
    });
  });
}

async function reloadAndRender() {
  await refreshAll();
  renderShell();
}

function drawHistoryChart(samples, tasks) {
  const canvas = qs("#historyChart");
  if (!canvas) return;
  const rect = canvas.getBoundingClientRect();
  canvas.width = Math.max(640, Math.floor(rect.width * devicePixelRatio));
  canvas.height = Math.max(260, Math.floor(rect.height * devicePixelRatio));
  const ctx = canvas.getContext("2d");
  ctx.scale(devicePixelRatio, devicePixelRatio);
  const width = canvas.width / devicePixelRatio;
  const height = canvas.height / devicePixelRatio;
  ctx.clearRect(0, 0, width, height);
  ctx.fillStyle = "#ffffff";
  ctx.fillRect(0, 0, width, height);
  const pad = { left: 46, right: 22, top: 18, bottom: 34 };
  const plotW = width - pad.left - pad.right;
  const plotH = height - pad.top - pad.bottom;
  ctx.strokeStyle = "#d8e0dd";
  ctx.lineWidth = 1;
  for (let i = 0; i <= 4; i++) {
    const y = pad.top + (plotH / 4) * i;
    ctx.beginPath();
    ctx.moveTo(pad.left, y);
    ctx.lineTo(width - pad.right, y);
    ctx.stroke();
  }
  if (!samples.length) {
    ctx.fillStyle = "#66737d";
    ctx.fillText("No samples", pad.left, pad.top + 24);
    return;
  }
  const sorted = [...samples].sort((a, b) => new Date(a.checked_at) - new Date(b.checked_at));
  const times = sorted.map((s) => new Date(s.checked_at).getTime());
  const minT = Math.min(...times);
  const maxT = Math.max(...times);
  const maxLatency = Math.max(100, ...sorted.map((s) => Number(s.latency_ms || 0)));
  const taskMap = new Map(tasks.map((task) => [task.id, task.name]));
  const colors = ["#0f766e", "#2563eb", "#b7791f", "#b91c1c", "#7c3aed", "#15803d"];
  const byTask = new Map();
  sorted.forEach((sample) => {
    if (!byTask.has(sample.task_id)) byTask.set(sample.task_id, []);
    byTask.get(sample.task_id).push(sample);
  });
  let colorIndex = 0;
  for (const [taskId, rows] of byTask.entries()) {
    const color = colors[colorIndex++ % colors.length];
    ctx.strokeStyle = color;
    ctx.lineWidth = 2;
    ctx.beginPath();
    rows.forEach((sample, index) => {
      const x = pad.left + ((new Date(sample.checked_at).getTime() - minT) / Math.max(1, maxT - minT)) * plotW;
      const y = pad.top + plotH - (Number(sample.latency_ms || 0) / maxLatency) * plotH;
      if (index === 0) ctx.moveTo(x, y);
      else ctx.lineTo(x, y);
    });
    ctx.stroke();
    ctx.fillStyle = color;
    ctx.fillText(taskMap.get(taskId) || `Task ${taskId}`, pad.left + 8, pad.top + 16 + colorIndex * 16);
  }
  ctx.fillStyle = "#66737d";
  ctx.fillText(`${Math.round(maxLatency)} ms`, 6, pad.top + 8);
  ctx.fillText("0 ms", 14, pad.top + plotH);
}

function refreshIcons() {
  if (window.lucide) window.lucide.createIcons({ attrs: { width: 17, height: 17, strokeWidth: 2 } });
}

init();
