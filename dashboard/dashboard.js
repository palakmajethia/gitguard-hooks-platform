/**
 * GitGuard Dashboard – dashboard.js
 * ------------------------------------
 * Handles all data fetching, Chart.js rendering, and UI updates
 * for the GitGuard analytics dashboard.
 *
 * Architecture:
 *   State        → single source of truth object
 *   API module   → fetch wrappers for all backend endpoints
 *   Charts module→ Chart.js instance management
 *   UI module    → DOM manipulation helpers
 *   App          → orchestrates everything, handles refresh/polling
 */

"use strict";

// ══════════════════════════════════════════════════════════════════
// Configuration
// ══════════════════════════════════════════════════════════════════

const CONFIG = {
  apiBase:        "http://localhost:5000",
  refreshInterval: 30_000,      // ms — auto-refresh every 30s
  requestTimeout:  8_000,       // ms
  maxTableRows:    50,
  chartAnimDuration: 500,       // ms
};

// ══════════════════════════════════════════════════════════════════
// State
// ══════════════════════════════════════════════════════════════════

const State = {
  analytics:   null,
  stats:       null,
  results:     [],
  isLoading:   false,
  lastUpdated: null,
  apiOnline:   false,
  refreshTimer: null,
  charts:      {},             // Chart.js instances keyed by canvas id
};

// ══════════════════════════════════════════════════════════════════
// API
// ══════════════════════════════════════════════════════════════════

const API = {
  async fetch(path, options = {}) {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), CONFIG.requestTimeout);

    try {
      const res = await fetch(`${CONFIG.apiBase}${path}`, {
        ...options,
        signal: controller.signal,
        headers: { "Content-Type": "application/json", ...options.headers },
      });
      clearTimeout(timer);

      if (!res.ok) throw new Error(`HTTP ${res.status} – ${res.statusText}`);
      return await res.json();
    } catch (err) {
      clearTimeout(timer);
      if (err.name === "AbortError") throw new Error("Request timed out");
      throw err;
    }
  },

  async getStats()     { return this.fetch("/api/stats"); },
  async getAnalytics() { return this.fetch("/api/analytics"); },
  async getResults(params = {}) {
    const qs = new URLSearchParams(params).toString();
    return this.fetch(`/api/results${qs ? "?" + qs : ""}`);
  },
  async getHealth()    { return this.fetch("/api/health"); },
};

// ══════════════════════════════════════════════════════════════════
// Chart.js global defaults
// ══════════════════════════════════════════════════════════════════

function initChartDefaults() {
  Chart.defaults.color           = "#9095b0";
  Chart.defaults.font.family     = "Inter, system-ui, sans-serif";
  Chart.defaults.font.size       = 11;
  Chart.defaults.plugins.legend.display = false;
  Chart.defaults.plugins.tooltip.backgroundColor = "#1a1d27";
  Chart.defaults.plugins.tooltip.borderColor     = "#2a2d3e";
  Chart.defaults.plugins.tooltip.borderWidth     = 1;
  Chart.defaults.plugins.tooltip.padding         = 10;
  Chart.defaults.plugins.tooltip.titleColor      = "#f0f2f8";
  Chart.defaults.plugins.tooltip.bodyColor       = "#9095b0";
  Chart.defaults.plugins.tooltip.cornerRadius    = 8;
}

// ══════════════════════════════════════════════════════════════════
// Charts module
// ══════════════════════════════════════════════════════════════════

const Charts = {

  /**
   * Destroys an existing chart instance before re-creating it.
   * Prevents Chart.js "canvas already in use" errors on refresh.
   */
  destroy(id) {
    if (State.charts[id]) {
      State.charts[id].destroy();
      delete State.charts[id];
    }
  },

  // ── 1. Pass / Fail Doughnut ────────────────────────────────────
  renderPassFail(data) {
    const id = "chartPassFail";
    this.destroy(id);
    const ctx = document.getElementById(id);
    if (!ctx) return;

    const total = data.data.reduce((a, b) => a + b, 0);

    State.charts[id] = new Chart(ctx, {
      type: "doughnut",
      data: {
        labels: data.labels,
        datasets: [{
          data:            data.data,
          backgroundColor: data.colors,
          borderColor:     "#1a1d27",
          borderWidth:     3,
          hoverOffset:     6,
        }],
      },
      options: {
        cutout: "72%",
        animation: { duration: CONFIG.chartAnimDuration },
        plugins: {
          legend: { display: false },
          tooltip: {
            callbacks: {
              label: ctx => {
                const pct = total > 0
                  ? ((ctx.raw / total) * 100).toFixed(1)
                  : "0.0";
                return `  ${ctx.label}: ${ctx.raw} (${pct}%)`;
              },
            },
          },
        },
      },
    });

    // Update legend
    const legendEl = document.getElementById("passFailLegend");
    if (legendEl) {
      legendEl.innerHTML = data.labels.map((label, i) => `
        <div class="legend-item">
          <div class="legend-dot" style="background:${data.colors[i]}"></div>
          <span class="legend-label">${label}</span>
          <span class="legend-value">${data.data[i].toLocaleString()}</span>
        </div>
      `).join("");
    }
  },

  // ── 2. Commit Types Bar ────────────────────────────────────────
  renderCommitTypes(data) {
    const id = "chartCommitTypes";
    this.destroy(id);
    const ctx = document.getElementById(id);
    if (!ctx || !data.labels.length) return;

    const colors = [
      "#22c55e","#ef4444","#3b82f6","#8b5cf6",
      "#f97316","#6b7280","#22d3ee","#facc15",
      "#c084fc","#f472b6","#34d399","#60a5fa",
    ];

    State.charts[id] = new Chart(ctx, {
      type: "bar",
      data: {
        labels: data.labels,
        datasets: [{
          data:            data.data,
          backgroundColor: data.labels.map((_, i) => colors[i % colors.length] + "cc"),
          borderColor:     data.labels.map((_, i) => colors[i % colors.length]),
          borderWidth:     1,
          borderRadius:    4,
        }],
      },
      options: {
        animation:   { duration: CONFIG.chartAnimDuration },
        responsive:  true,
        plugins:     { legend: { display: false } },
        scales: {
          x: {
            grid: { color: "#2a2d3e" },
            ticks: { color: "#9095b0" },
          },
          y: {
            grid:      { color: "#2a2d3e" },
            ticks:     { color: "#9095b0", stepSize: 1 },
            beginAtZero: true,
          },
        },
      },
    });
  },

  // ── 3. Hook Breakdown Grouped Bar ─────────────────────────────
  renderHookBreakdown(data) {
    const id = "chartHookBreakdown";
    this.destroy(id);
    const ctx = document.getElementById(id);
    if (!ctx || !data.labels.length) return;

    State.charts[id] = new Chart(ctx, {
      type: "bar",
      data: {
        labels: data.labels,
        datasets: [
          {
            label:           "Pass",
            data:            data.pass_counts,
            backgroundColor: "rgba(34,197,94,0.7)",
            borderColor:     "#22c55e",
            borderWidth:     1,
            borderRadius:    4,
          },
          {
            label:           "Fail",
            data:            data.fail_counts,
            backgroundColor: "rgba(239,68,68,0.7)",
            borderColor:     "#ef4444",
            borderWidth:     1,
            borderRadius:    4,
          },
        ],
      },
      options: {
        animation:  { duration: CONFIG.chartAnimDuration },
        responsive: true,
        plugins: {
          legend: {
            display:  true,
            position: "top",
            labels:   { color: "#9095b0", boxWidth: 12, padding: 16 },
          },
        },
        scales: {
          x: { grid: { color: "#2a2d3e" }, ticks: { color: "#9095b0" } },
          y: {
            grid:        { color: "#2a2d3e" },
            ticks:       { color: "#9095b0", stepSize: 1 },
            beginAtZero: true,
          },
        },
      },
    });
  },

  // ── 4. Activity Timeline Line Chart ───────────────────────────
  renderTimeline(data) {
    const id = "chartTimeline";
    this.destroy(id);
    const ctx = document.getElementById(id);
    if (!ctx || !data.length) return;

    // Show only last 30 labels — abbreviate dates
    const labels = data.map(d => {
      const date = new Date(d.date + "T00:00:00Z");
      return date.toLocaleDateString("en-US", { month: "short", day: "numeric" });
    });
    const counts = data.map(d => d.count);

    State.charts[id] = new Chart(ctx, {
      type: "line",
      data: {
        labels,
        datasets: [{
          label:           "Hook Events",
          data:            counts,
          borderColor:     "#6366f1",
          backgroundColor: "rgba(99,102,241,0.08)",
          borderWidth:     2,
          pointRadius:     3,
          pointHoverRadius:5,
          pointBackgroundColor: "#6366f1",
          fill:            true,
          tension:         0.4,
        }],
      },
      options: {
        animation:  { duration: CONFIG.chartAnimDuration },
        responsive: true,
        plugins:    { legend: { display: false } },
        scales: {
          x: {
            grid:  { color: "#2a2d3e", drawBorder: false },
            ticks: {
              color:      "#9095b0",
              maxTicksLimit: 10,
              maxRotation: 0,
            },
          },
          y: {
            grid:        { color: "#2a2d3e", drawBorder: false },
            ticks:       { color: "#9095b0", stepSize: 1 },
            beginAtZero: true,
          },
        },
      },
    });
  },

  // ── 5. Hourly Distribution Bar ────────────────────────────────
  renderHourly(data) {
    const id = "chartHourly";
    this.destroy(id);
    const ctx = document.getElementById(id);
    if (!ctx) return;

    const maxCount = Math.max(...data.map(d => d.count), 1);

    State.charts[id] = new Chart(ctx, {
      type: "bar",
      data: {
        labels: data.map(d => `${String(d.hour).padStart(2,"0")}:00`),
        datasets: [{
          label:           "Events",
          data:            data.map(d => d.count),
          backgroundColor: data.map(d => {
            const intensity = d.count / maxCount;
            return `rgba(99,102,241,${0.2 + intensity * 0.7})`;
          }),
          borderColor:     "rgba(99,102,241,0.5)",
          borderWidth:     1,
          borderRadius:    3,
        }],
      },
      options: {
        animation:  { duration: CONFIG.chartAnimDuration },
        responsive: true,
        plugins:    { legend: { display: false } },
        scales: {
          x: {
            grid:  { display: false },
            ticks: { color: "#9095b0", maxTicksLimit: 8, maxRotation: 0 },
          },
          y: {
            grid:        { color: "#2a2d3e", drawBorder: false },
            ticks:       { color: "#9095b0", stepSize: 1 },
            beginAtZero: true,
          },
        },
      },
    });
  },
};

// ══════════════════════════════════════════════════════════════════
// UI Helpers
// ══════════════════════════════════════════════════════════════════

const UI = {

  // ── DOM query shortcuts ─────────────────────────────────────────
  $(id)    { return document.getElementById(id); },
  $$(sel)  { return document.querySelectorAll(sel); },

  // ── Stat card value updater ─────────────────────────────────────
  setStat(id, value, sub = null) {
    const el = this.$(id);
    if (el) el.textContent = value;
    if (sub !== null) {
      const subEl = this.$(`${id}Sub`);
      if (subEl) subEl.textContent = sub;
    }
  },

  // ── Render stat cards from stats payload ────────────────────────
  renderStats(stats) {
    this.setStat("statTotal",      stats.total_commits.toLocaleString());
    this.setStat("statPassed",     stats.total_passed.toLocaleString());
    this.setStat("statFailed",     stats.total_failed.toLocaleString());
    this.setStat("statPassRate",   stats.pass_rate + "%");
    this.setStat("statToday",      stats.hooks_today.toLocaleString());
    this.setStat("statWeek",       stats.hooks_this_week.toLocaleString());
    this.setStat("statMostHook",   stats.most_active_hook || "—");
    this.setStat("statError",      this.truncate(stats.most_common_error, 40));
    this.setStat("statAvgDaily",   stats.avg_daily_commits.toLocaleString());
  },

  // ── Render top violations list ──────────────────────────────────
  renderViolations(violations) {
    const el = this.$("violationsList");
    if (!el) return;

    if (!violations || violations.length === 0) {
      el.innerHTML = `<div class="empty-state"><div class="empty-icon">✅</div>No violations recorded</div>`;
      return;
    }

    el.innerHTML = violations.map((v, i) => `
      <div class="violation-item">
        <div class="violation-rank">${i + 1}</div>
        <div class="violation-text">${this.escHtml(this.truncate(v.violation, 90))}</div>
        <div class="violation-count">×${v.count}</div>
      </div>
    `).join("");
  },

  // ── Render branch activity mini-bars ───────────────────────────
  renderBranchActivity(branches) {
    const el = this.$("branchActivity");
    if (!el || !branches.length) return;

    const max = Math.max(...branches.map(b => b.count), 1);

    el.innerHTML = branches.map(b => `
      <div class="timeline-bar-row">
        <div class="timeline-label" title="${this.escHtml(b.branch)}">${this.truncate(b.branch, 8)}</div>
        <div class="timeline-track">
          <div class="timeline-fill" style="width:${(b.count/max*100).toFixed(1)}%"></div>
        </div>
        <div class="timeline-count">${b.count}</div>
      </div>
    `).join("");
  },

  // ── Render recent failures table ────────────────────────────────
  renderRecentFailures(failures) {
    const tbody = this.$("failuresTableBody");
    if (!tbody) return;

    if (!failures || failures.length === 0) {
      tbody.innerHTML = `
        <tr><td colspan="5" class="empty-state">
          <div class="empty-icon">🎉</div>No recent failures
        </td></tr>`;
      return;
    }

    tbody.innerHTML = failures.map(f => {
      const dt = new Date(f.created_at).toLocaleString("en-US", {
        month: "short", day: "numeric",
        hour: "2-digit", minute: "2-digit"
      });
      const violations = Array.isArray(f.violations_preview)
        ? f.violations_preview.map(v => `<div style="font-size:0.7rem;color:var(--text-muted)">${this.escHtml(this.truncate(v,60))}</div>`).join("")
        : "";

      return `
        <tr>
          <td><span class="badge badge-fail">✘ fail</span></td>
          <td>${this.hookBadge(f.hook_name)}</td>
          <td>${this.commitChip(f.commit_type)}</td>
          <td>
            <code style="font-size:0.72rem;color:var(--text-secondary)">${this.escHtml(f.branch || "—")}</code>
            ${violations}
          </td>
          <td style="color:var(--text-muted);white-space:nowrap">${dt}</td>
        </tr>`;
    }).join("");
  },

  // ── Render full results table ───────────────────────────────────
  renderResultsTable(results) {
    const tbody = this.$("resultsTableBody");
    if (!tbody) return;

    if (!results || results.length === 0) {
      tbody.innerHTML = `<tr><td colspan="6" class="empty-state"><div class="empty-icon">📭</div>No results yet</td></tr>`;
      return;
    }

    tbody.innerHTML = results.slice(0, CONFIG.maxTableRows).map(r => {
      const dt = new Date(r.created_at).toLocaleString("en-US", {
        month: "short", day: "numeric",
        hour: "2-digit", minute: "2-digit"
      });
      const statusBadge = r.status === "pass"
        ? `<span class="badge badge-pass">✔ pass</span>`
        : `<span class="badge badge-fail">✘ fail</span>`;

      const vCount = Array.isArray(r.violations) ? r.violations.length : 0;
      const vText  = vCount > 0
        ? `<span class="badge badge-warn">${vCount} issue${vCount > 1 ? "s" : ""}</span>`
        : `<span style="color:var(--text-muted);font-size:0.72rem">clean</span>`;

      return `
        <tr>
          <td style="color:var(--text-muted);font-size:0.7rem">#${r.id}</td>
          <td>${statusBadge}</td>
          <td>${this.hookBadge(r.hook_name)}</td>
          <td>${this.commitChip(r.commit_type)}</td>
          <td>
            <code style="font-size:0.72rem;color:var(--text-secondary)">${this.escHtml(r.branch || "—")}</code>
          </td>
          <td>${vText}</td>
          <td style="color:var(--text-muted);white-space:nowrap">${dt}</td>
        </tr>`;
    }).join("");
  },

  // ── Hook name → colored badge ───────────────────────────────────
  hookBadge(hookName) {
    const map = {
      "file_size_checker": "badge-info",
      "secret_scanner":    "badge-fail",
      "commit_validator":  "badge-purple",
      "test_runner":       "badge-warn",
      "pre-commit":        "badge-info",
      "commit-msg":        "badge-purple",
      "pre-push":          "badge-warn",
    };
    const cls = map[hookName] || "badge-neutral";
    return `<span class="badge ${cls}">${this.escHtml(hookName || "—")}</span>`;
  },

  // ── Commit type → chip ──────────────────────────────────────────
  commitChip(type) {
    if (!type) return `<span style="color:var(--text-muted)">—</span>`;
    const cls = `chip-${type}` in document.styleSheets[0]
      ? `chip-${type}`
      : ["feat","fix","docs","refactor","test","chore","style","perf","ci"].includes(type)
        ? `chip-${type}`
        : "chip-default";
    return `<span class="commit-chip ${cls}">${this.escHtml(type)}</span>`;
  },

  // ── API status indicator ────────────────────────────────────────
  setApiStatus(online) {
    State.apiOnline = online;
    const dot   = this.$("apiStatusDot");
    const label = this.$("apiStatusLabel");
    if (dot) {
      dot.className = `status-dot ${online ? "pulse" : ""}`;
    }
    if (label) {
      label.textContent = online ? "API Online" : "API Offline";
    }
  },

  // ── Last updated timestamp ──────────────────────────────────────
  setLastUpdated() {
    State.lastUpdated = new Date();
    const el = this.$("lastUpdated");
    if (el) {
      el.textContent = `Updated ${State.lastUpdated.toLocaleTimeString()}`;
    }
  },

  // ── Loading overlay ─────────────────────────────────────────────
  showLoading(show) {
    const el = this.$("loadingOverlay");
    if (el) el.classList.toggle("hidden", !show);
  },

  // ── Refresh indicator ────────────────────────────────────────────
  setRefreshing(active) {
    const el = this.$("refreshIndicator");
    if (el) el.classList.toggle("refreshing", active);
  },

  // ── Toast notifications ─────────────────────────────────────────
  toast(message, type = "info") {
    const container = this.$("toastContainer");
    if (!container) return;

    const icons = { success: "✔", error: "✘", info: "ℹ" };
    const div   = document.createElement("div");
    div.className = `toast toast-${type}`;
    div.innerHTML = `<span>${icons[type] || "ℹ"}</span><span>${this.escHtml(message)}</span>`;
    container.appendChild(div);

    setTimeout(() => div.remove(), 4000);
  },

  // ── Utilities ───────────────────────────────────────────────────
  escHtml(str) {
    return String(str)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  },

  truncate(str, len) {
    return str && str.length > len ? str.slice(0, len) + "…" : (str || "");
  },
};

// ══════════════════════════════════════════════════════════════════
// Data loading & rendering orchestration
// ══════════════════════════════════════════════════════════════════

async function loadAll(isInitial = false) {
  if (State.isLoading) return;
  State.isLoading = true;

  if (isInitial) UI.showLoading(true);
  else UI.setRefreshing(true);

  try {
    // Run all API calls in parallel for speed
    const [analyticsRes, resultsRes] = await Promise.all([
      API.getAnalytics(),
      API.getResults({ limit: CONFIG.maxTableRows }),
    ]);

    State.analytics = analyticsRes.data;
    State.results   = resultsRes.data;
    State.stats     = analyticsRes.data.summary;

    UI.setApiStatus(true);

    // ── Render stat cards ────────────────────────────────────────
    UI.renderStats(State.stats);

    // ── Render charts ────────────────────────────────────────────
    Charts.renderPassFail(State.analytics.pass_fail_chart);
    Charts.renderCommitTypes(State.analytics.commit_types_chart);
    Charts.renderHookBreakdown(State.analytics.hook_breakdown);
    Charts.renderTimeline(State.analytics.activity_timeline);
    Charts.renderHourly(State.analytics.hourly_distribution);

    // ── Render lists & tables ────────────────────────────────────
    UI.renderViolations(State.analytics.top_violations);
    UI.renderBranchActivity(State.analytics.branch_activity);
    UI.renderRecentFailures(State.analytics.recent_failures);
    UI.renderResultsTable(State.results);

    UI.setLastUpdated();
    if (!isInitial) UI.toast("Dashboard refreshed", "success");

  } catch (err) {
    console.error("GitGuard API error:", err);
    UI.setApiStatus(false);
    UI.toast(`API Error: ${err.message}`, "error");
  } finally {
    State.isLoading = false;
    if (isInitial) UI.showLoading(false);
    UI.setRefreshing(false);
  }
}

// ══════════════════════════════════════════════════════════════════
// Auto-refresh
// ══════════════════════════════════════════════════════════════════

function startAutoRefresh() {
  stopAutoRefresh();
  State.refreshTimer = setInterval(() => loadAll(false), CONFIG.refreshInterval);
}

function stopAutoRefresh() {
  if (State.refreshTimer) clearInterval(State.refreshTimer);
}

// ══════════════════════════════════════════════════════════════════
// Event listeners
// ══════════════════════════════════════════════════════════════════

function bindEvents() {
  // Manual refresh button
  const refreshBtn = UI.$("btnRefresh");
  if (refreshBtn) {
    refreshBtn.addEventListener("click", () => loadAll(false));
  }

  // Clear all results button
  const clearBtn = UI.$("btnClearResults");
  if (clearBtn) {
    clearBtn.addEventListener("click", async () => {
      if (!confirm("Delete ALL hook results? This cannot be undone.")) return;
      try {
        await API.fetch("/api/results?confirm=yes", { method: "DELETE" });
        UI.toast("All results cleared", "success");
        await loadAll(false);
      } catch (err) {
        UI.toast(`Clear failed: ${err.message}`, "error");
      }
    });
  }

  // Sidebar nav items
  UI.$$(".nav-item[data-section]").forEach(btn => {
    btn.addEventListener("click", () => {
      UI.$$(".nav-item").forEach(b => b.classList.remove("active"));
      btn.classList.add("active");

      const section = btn.dataset.section;
      const el = UI.$(section);
      if (el) el.scrollIntoView({ behavior: "smooth", block: "start" });
    });
  });

  // Visibility — pause refresh when tab hidden
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) stopAutoRefresh();
    else { loadAll(false); startAutoRefresh(); }
  });
}

// ══════════════════════════════════════════════════════════════════
// Boot
// ══════════════════════════════════════════════════════════════════

async function init() {
  initChartDefaults();
  bindEvents();
  await loadAll(true);
  startAutoRefresh();
}

document.addEventListener("DOMContentLoaded", init);
