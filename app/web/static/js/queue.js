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
  function required(element, name) {
    if (!element) throw new Error("Missing page element: " + name);
    return element;
  }
  function byId(id, type) {
    const node = required(document.getElementById(id), id);
    if (type && !(node instanceof type)) throw new Error("Unexpected control type: " + id);
    return node;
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

  // frontend/queue.ts
  var require_queue = __commonJS({
    "frontend/queue.ts"() {
      init_contracts();
      init_dom();
      init_queue();
      var toggle = byId("auto-refresh-toggle", HTMLInputElement);
      var intervalInput = byId("refresh-interval", HTMLInputElement);
      var countdownDisplay = byId("refresh-countdown");
      var failure = byId("queue-refresh-status");
      var saved = localStorage.getItem("queue-refresh-enabled");
      if (saved !== null) toggle.checked = saved === "true";
      intervalInput.value = localStorage.getItem("queue-refresh-interval") ?? intervalInput.value;
      var busy = false;
      var seconds = 30;
      var timeLeft = seconds;
      function startTimer() {
        seconds = Math.min(300, Math.max(5, Number.parseInt(intervalInput.value, 10) || 5));
        intervalInput.value = String(seconds);
        timeLeft = seconds;
        countdownDisplay.textContent = toggle.checked ? String(timeLeft) + "s" : "Off";
        for (const style of ["bg-primary-500/20", "text-link"])
          countdownDisplay.classList.toggle(style, toggle.checked);
        for (const style of ["bg-ink/5", "text-text-muted"])
          countdownDisplay.classList.toggle(style, !toggle.checked);
      }
      startTimer();
      for (const element of [toggle, intervalInput])
        element.addEventListener("change", () => {
          startTimer();
          localStorage.setItem("queue-refresh-interval", intervalInput.value);
          localStorage.setItem("queue-refresh-enabled", String(toggle.checked));
        });
      function metric(value) {
        if (typeof value !== "number" || !Number.isFinite(value) || value < 0)
          throw Error("Invalid measurement");
        return value;
      }
      function operationStatus(value) {
        const row = record(value);
        const disk = record(row.disk);
        const used = metric(disk.used_percent);
        if (used > 100) throw Error("Invalid disk usage");
        const active = row.active_job === null ? null : record(row.active_job);
        const worker = record(row.worker);
        const retry = row.next_retry === null ? null : record(row.next_retry);
        return {
          next_feed_check: string(row.next_feed_check),
          next_retry: retry ? { next_run_at: string(retry.next_run_at) } : null,
          step: active ? string(active.processing_step ?? "running") : string(worker.label),
          memory: row.memory === null ? null : metric(record(row.memory).used_percent),
          load: row.load_average === null ? null : metric(record(row.load_average).one_minute),
          free: string(disk.free_display),
          used,
          breakdown: list(disk.breakdown, (value2) => {
            const item = record(value2);
            count(item.bytes);
            return { label: string(item.label), display: string(item.display) };
          })
        };
      }
      function setLocalTime(el, iso, prefix) {
        const lt = window.AppLocalTime;
        const local = lt ? lt.formatIso(iso, "datetime") : "";
        el.textContent = prefix + (local || iso);
        el.title = local && local !== iso ? `${local} (UTC: ${iso})` : iso || "";
      }
      function show(selector, value, root = document) {
        const node = root.querySelector(selector);
        if (node) node.textContent = String(value);
      }
      function storageLine(item) {
        const div = document.createElement("div");
        div.className = "flex justify-between gap-3 text-xs";
        const label = document.createElement("span");
        label.className = "text-text-muted truncate";
        label.textContent = item.label;
        const size = document.createElement("span");
        size.className = "text-text-secondary font-mono";
        size.textContent = item.display;
        div.append(label, size);
        return div;
      }
      function renderStatus(status) {
        show("[data-disk-free]", status.free);
        show("[data-disk-used]", status.used);
        const diskBar = document.querySelector("[data-disk-used-bar]");
        if (diskBar) diskBar.style.width = String(status.used) + "%";
        document.querySelector("[data-storage-breakdown]")?.replaceChildren(...status.breakdown.map(storageLine));
        if (status.memory !== null) show("[data-memory-used]", status.memory);
        if (status.load !== null) show("[data-load-average]", status.load);
        const feedCheck = document.querySelector("[data-next-feed-check]");
        if (feedCheck) setLocalTime(feedCheck, status.next_feed_check, "");
        const retry = document.querySelector("[data-next-retry]");
        if (retry) {
          if (status.next_retry) setLocalTime(retry, status.next_retry.next_run_at, "Retry: ");
          else {
            retry.textContent = "No retries scheduled";
            retry.removeAttribute("title");
          }
        }
        show("[data-active-job-step]", status.step);
      }
      async function refreshQueueState() {
        busy = true;
        try {
          const response = await fetch("/api/queue/status", { headers: { Accept: "application/json" } });
          if (!response.ok) throw Error("Queue status unavailable");
          const payload = await objectResponse(response);
          const items = list(payload.queue, queueState);
          const status = operationStatus(payload.operation_status);
          if (new Set(items.map((item) => item.id)).size !== items.length)
            throw Error("Duplicate queue item");
          const cards = Array.from(document.querySelectorAll("[data-queue-item]"));
          if (cards.length !== items.length || items.some(
            (item, i) => cards[i]?.dataset.queueItem !== String(item.id) || cards[i].dataset.currentStatus !== item.status
          )) {
            window.location.reload();
            return;
          }
          cards.forEach((card, i) => {
            const item = items[i];
            if (!item) return;
            show("[data-progress-step]", item.processing_step ?? "", card);
            show("[data-progress-percent]", String(item.progress) + "%", card);
            const bar = card.querySelector("[data-progress-bar]");
            if (bar) bar.style.width = String(item.progress) + "%";
          });
          renderStatus(status);
          failure.textContent = "";
        } catch {
          failure.textContent = "Queue refresh failed. Showing the last available status.";
        } finally {
          busy = false;
          timeLeft = seconds;
        }
      }
      setInterval(() => {
        if (!toggle.checked || busy) return;
        timeLeft--;
        if (timeLeft <= 0) void refreshQueueState();
        countdownDisplay.textContent = String(timeLeft) + "s";
      }, 1e3);
    }
  });
  require_queue();
})();
