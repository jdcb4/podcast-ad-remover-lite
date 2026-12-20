// Generated from frontend/ by npm run build:browser.
"use strict";
(() => {
  var __getOwnPropNames = Object.getOwnPropertyNames;
  var __esm = (fn, res, err) => function __init() {
    if (err) throw err[0];
    try {
      return fn && (res = (0, fn[__getOwnPropNames(fn)[0]])(fn = 0)), res;
    } catch (e) {
      throw err = [e], e;
    }
  };
  var __commonJS = (cb, mod) => function __require() {
    try {
      return mod || (0, cb[__getOwnPropNames(cb)[0]])((mod = { exports: {} }).exports, mod), mod.exports;
    } catch (e) {
      throw mod = 0, e;
    }
  };

  // frontend/lib/contracts.ts
  function isRecord(value) {
    return typeof value === "object" && value !== null && !Array.isArray(value);
  }
  function record(value) {
    if (!isRecord(value)) throw new Error("Expected an object");
    return value;
  }
  function string(value) {
    if (typeof value !== "string") throw new Error("Expected text");
    return value;
  }
  function count(value) {
    if (typeof value !== "number" || !Number.isSafeInteger(value) || value < 0)
      throw new Error("Expected a non-negative integer");
    return value;
  }
  function list(value, parse) {
    if (!Array.isArray(value)) throw new Error("Expected a list");
    return value.map(parse);
  }
  async function objectResponse(response) {
    const type = response.headers.get("content-type");
    if (type && !/^application\/(?:[\w.+-]+\+)?json\b/i.test(type)) throw new Error("Expected JSON");
    return record(await response.json());
  }
  var init_contracts = __esm({
    "frontend/lib/contracts.ts"() {
      "use strict";
    }
  });

  // frontend/lib/dom.ts
  function target(event) {
    return event.target instanceof Element ? event.target : null;
  }
  var init_dom = __esm({
    "frontend/lib/dom.ts"() {
      "use strict";
    }
  });

  // frontend/lib/queue.ts
  function queueState(value) {
    const row = record(value);
    const id = count(row.id);
    if (id === 0) throw Error("Invalid queue item");
    const progress = count(row.progress);
    const status = string(row.status);
    if (progress > 100 || !["pending", "processing", "rate_limited", "failed"].includes(status))
      throw new Error("Invalid queue state");
    return {
      id,
      processing_step: row.processing_step === null ? null : string(row.processing_step),
      status,
      progress
    };
  }
  var init_queue = __esm({
    "frontend/lib/queue.ts"() {
      "use strict";
      init_contracts();
    }
  });

  // frontend/dashboard-refresh.ts
  var require_dashboard_refresh = __commonJS({
    "frontend/dashboard-refresh.ts"() {
      init_contracts();
      init_dom();
      init_queue();
      function queueItem(value) {
        const row = record(value);
        return { ...queueState(row), title: string(row.title), podcast_title: string(row.podcast_title) };
      }
      function statusBadge(item) {
        const badge = document.createElement("span");
        if (item.status === "processing") {
          badge.className = "badge-info animate-pulse";
          badge.textContent = "Processing";
        } else if (item.status === "rate_limited") {
          badge.className = "badge-warning";
          badge.textContent = "Rate Limited";
        } else if (item.status === "failed") {
          badge.className = "badge-secondary";
          badge.textContent = "Retry Pending";
        } else {
          badge.className = "badge-neutral";
          badge.textContent = "Queued";
        }
        return badge;
      }
      function renderQueue(items, queueContent, queueRegion, queueCount) {
        queueContent.replaceChildren();
        items.forEach((item) => {
          const card = document.createElement("div");
          card.className = "queue-item p-4 bg-surface-elevated rounded-xl border border-ink/[0.06]";
          const header = document.createElement("div");
          header.className = "flex items-start justify-between mb-2";
          const text = document.createElement("div");
          text.className = "flex-1 min-w-0 mr-4";
          const title = document.createElement("p");
          title.className = "font-medium text-sm truncate";
          title.textContent = item.title;
          const podcast = document.createElement("p");
          podcast.className = "text-xs text-text-muted";
          podcast.textContent = item.podcast_title;
          const badgeWrap = document.createElement("div");
          badgeWrap.className = "flex-shrink-0";
          text.append(title, podcast);
          badgeWrap.append(statusBadge(item));
          header.append(text, badgeWrap);
          card.append(header);
          if (item.status === "processing" && item.processing_step) {
            const progressWrap = document.createElement("div");
            progressWrap.className = "mt-3";
            const labels = document.createElement("div");
            labels.className = "flex justify-between items-center text-xs mb-1.5";
            const step = document.createElement("span");
            step.className = "text-link font-medium";
            step.textContent = item.processing_step;
            const amount = document.createElement("span");
            amount.className = "text-text-muted";
            amount.textContent = `${item.progress}%`;
            const bar = document.createElement("div");
            bar.className = "progress-bar";
            const fill = document.createElement("div");
            fill.className = "progress-bar-fill";
            fill.style.width = `${item.progress}%`;
            labels.append(step, amount);
            bar.append(fill);
            progressWrap.append(labels, bar);
            card.append(progressWrap);
          }
          queueContent.append(card);
        });
        queueCount.textContent = `${items.length} item${items.length === 1 ? "" : "s"}`;
        queueRegion.classList.toggle("hidden", items.length === 0);
      }
      function initQueue() {
        const queueRegion = document.getElementById("dashboard-queue-region");
        const queueContent = document.getElementById("queue-content");
        const queueCount = document.getElementById("queue-total-count");
        const queueStatus = document.getElementById("queue-refresh-status");
        const toggle = document.getElementById("auto-refresh-toggle");
        const intervalInput = document.getElementById("refresh-interval");
        const countdown = document.getElementById("refresh-countdown");
        if (!queueRegion || !queueContent || !queueCount || !queueStatus || !(toggle instanceof HTMLInputElement) || !(intervalInput instanceof HTMLInputElement) || !countdown)
          return;
        queueStatus.setAttribute("role", "status");
        let timeLeft = 30;
        const refreshQueue = async () => {
          if (queueRegion.getAttribute("aria-busy") === "true") return;
          queueRegion.setAttribute("aria-busy", "true");
          try {
            const response = await fetch("/api/dashboard/queue", {
              headers: { Accept: "application/json", "X-Requested-With": "fetch" },
              credentials: "same-origin"
            });
            if (!response.ok) throw new Error(`Request failed (${response.status})`);
            const result = await objectResponse(response);
            const items = list(result.items, queueItem);
            if (count(result.total) !== items.length) throw new Error("Inconsistent queue size");
            renderQueue(items, queueContent, queueRegion, queueCount);
            queueStatus.classList.add("hidden");
            queueStatus.textContent = "";
          } catch {
            queueRegion.classList.remove("hidden");
            queueStatus.textContent = "Queue refresh failed. Use Refresh to reload the full page.";
            queueStatus.classList.remove("hidden");
          } finally {
            queueRegion.setAttribute("aria-busy", "false");
          }
        };
        const normalizedInterval = () => {
          let value = Number.parseInt(intervalInput.value, 10);
          if (!Number.isFinite(value)) value = 30;
          value = Math.max(5, Math.min(300, value));
          intervalInput.value = String(value);
          return value;
        };
        const resetCountdown = () => {
          timeLeft = normalizedInterval();
          countdown.textContent = toggle.checked ? `${timeLeft}s` : "Off";
          countdown.classList.toggle("bg-primary-500/20", toggle.checked);
          countdown.classList.toggle("text-link", toggle.checked);
          countdown.classList.toggle("bg-ink/5", !toggle.checked);
          countdown.classList.toggle("text-text-muted", !toggle.checked);
        };
        const tick = () => {
          if (!toggle.checked) return;
          timeLeft -= 1;
          if (timeLeft <= 0) {
            refreshQueue().catch(() => console.error("dashboard-refresh: refreshQueue failed"));
            resetCountdown();
          } else {
            countdown.textContent = `${timeLeft}s`;
          }
        };
        const savedInterval = localStorage.getItem("dashboard-refresh-interval");
        const savedToggle = localStorage.getItem("dashboard-refresh-enabled");
        if (savedInterval) intervalInput.value = savedInterval;
        if (savedToggle !== null) toggle.checked = savedToggle === "true";
        resetCountdown();
        window.setInterval(tick, 1e3);
        toggle.addEventListener("change", () => {
          localStorage.setItem("dashboard-refresh-enabled", String(toggle.checked));
          resetCountdown();
        });
        intervalInput.addEventListener("change", () => {
          localStorage.setItem("dashboard-refresh-interval", String(normalizedInterval()));
          resetCountdown();
        });
      }
      initQueue();
      async function switchLibraryView(view, { updateHistory = true } = {}) {
        const region = document.getElementById("dashboard-library-region");
        const currentResults = document.getElementById("dashboard-podcast-results");
        if (!view || !region || !currentResults || !["mine", "library"].includes(view)) return;
        region.setAttribute("aria-busy", "true");
        try {
          const response = await fetch(`/?view=${encodeURIComponent(view)}`, {
            headers: { Accept: "text/html", "X-Requested-With": "fetch" },
            credentials: "same-origin"
          });
          if (!response.ok) throw new Error(`Request failed (${response.status})`);
          const html = await response.text();
          const page = new DOMParser().parseFromString(html, "text/html");
          const nextResults = page.getElementById("dashboard-podcast-results");
          if (!nextResults) throw new Error("Podcast results were missing");
          currentResults.replaceChildren(
            ...Array.from(nextResults.childNodes).map((node) => node.cloneNode(true))
          );
          currentResults.dataset.libraryView = view;
          const heading = document.querySelector("[data-library-heading]");
          if (heading) heading.textContent = view === "library" ? "Library" : "My Pods";
          const grid = document.getElementById("podcast-grid");
          if (grid) grid.dataset.libraryView = view;
          document.querySelectorAll("[data-library-view-link]").forEach((link) => {
            const active = link.dataset.libraryViewLink === view;
            link.classList.toggle("btn-primary", active);
            link.classList.toggle("btn-secondary", !active);
            link.setAttribute("aria-current", active ? "page" : "false");
          });
          if (updateHistory) history.pushState({ libraryView: view }, "", `/?view=${view}`);
          document.dispatchEvent(
            new CustomEvent("dashboard-library-results-changed", { detail: { view } })
          );
        } catch {
          window.location.assign(`/?view=${encodeURIComponent(view)}`);
        } finally {
          region.setAttribute("aria-busy", "false");
        }
      }
      document.addEventListener("click", (event) => {
        const link = target(event)?.closest("[data-library-view-link]");
        if (!link || event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey)
          return;
        event.preventDefault();
        switchLibraryView(link.dataset.libraryViewLink).catch(
          () => console.error("dashboard-refresh: switchLibraryView failed")
        );
      });
      window.addEventListener("popstate", () => {
        const view = new URL(window.location.href).searchParams.get("view") ?? "mine";
        switchLibraryView(view, { updateHistory: false }).catch(
          () => console.error("dashboard-refresh: switchLibraryView failed")
        );
      });
    }
  });
  require_dashboard_refresh();
})();
