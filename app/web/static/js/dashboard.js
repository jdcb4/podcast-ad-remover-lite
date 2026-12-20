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
  function message(error) {
    return error instanceof Error ? error.message : "Unexpected error";
  }
  function run(action) {
    return (event) => {
      action(event).catch((error) => {
        console.error("Browser action failed", error instanceof Error ? error.name : "unknown");
        window.appToast("The action could not be completed. Please try again.", { type: "error" });
      });
    };
  }
  var init_dom = __esm({
    "frontend/lib/dom.ts"() {
      "use strict";
    }
  });

  // frontend/dashboard.ts
  var require_dashboard = __commonJS({
    "frontend/dashboard.ts"() {
      init_contracts();
      init_dom();
      var query = byId("search-input", HTMLInputElement);
      var results = byId("search-results");
      var searchButton = byId("search-podcasts", HTMLButtonElement);
      var queueToggle = document.getElementById("toggle-queue");
      queueToggle?.addEventListener("click", () => {
        const hidden = byId("queue-content").classList.toggle("hidden");
        byId("queue-chevron").classList.toggle("rotate-180", !hidden);
        queueToggle.setAttribute("aria-expanded", String(!hidden));
      });
      function httpUrl(raw) {
        if (!raw) return "";
        const url = new URL(string(raw));
        if (!["http:", "https:"].includes(url.protocol)) throw Error("Invalid search link");
        return url.href;
      }
      function searchResult(value) {
        const row = record(value);
        return {
          title: string(row.title ?? "Untitled podcast"),
          description: string(row.description ?? ""),
          image: httpUrl(row.image),
          feed: httpUrl(row.feed_url)
        };
      }
      function resultCard(podcast) {
        const item = document.createElement("div");
        item.className = "flex flex-col sm:flex-row sm:items-center gap-4 p-4 bg-surface-base rounded-xl border border-ink/[0.06] hover:border-primary-500/30 transition-colors";
        const detail = document.createElement("div");
        detail.className = "flex items-center gap-4 flex-1 min-w-0";
        const image = document.createElement("img");
        image.alt = "";
        image.className = "w-14 h-14 shrink-0 rounded-lg object-cover bg-surface-hover";
        image.src = podcast.image || "/static/unified_feed_cover.png";
        const text = document.createElement("div");
        text.className = "min-w-0";
        const title = document.createElement("h4");
        title.className = "font-bold text-sm sm:truncate";
        title.textContent = podcast.title || "Untitled podcast";
        const description = document.createElement("p");
        description.className = "text-xs text-text-muted line-clamp-2 sm:truncate";
        description.textContent = podcast.description;
        text.append(title, description);
        detail.append(image, text);
        const form = document.createElement("form");
        form.className = "flex items-center gap-2 sm:shrink-0";
        form.action = "/add";
        form.method = "post";
        const url = document.createElement("input");
        url.name = "feed_url";
        url.type = "hidden";
        url.value = podcast.feed;
        const select = document.createElement("select");
        select.className = "select text-sm py-2 min-w-[80px]";
        select.name = "initial_count";
        select.setAttribute("aria-label", "Episodes to download");
        select.add(new Option("Use global setting", "inherit", true, true));
        const limits = /* @__PURE__ */ new Set([0, 1, 3, 5, 10, count(Number(results.dataset.retentionLimit))]);
        for (const value of [...limits].sort((a, b) => a - b))
          select.add(new Option(String(value) + (value === 1 ? " ep" : " eps"), String(value)));
        const add = document.createElement("button");
        add.className = "btn-primary btn-sm";
        add.type = "submit";
        add.textContent = "Add";
        add.disabled = !podcast.feed;
        form.append(url, select, add);
        item.append(detail, form);
        return item;
      }
      function showStatus(text, style) {
        const status = document.createElement("div");
        status.className = style;
        status.textContent = text;
        results.replaceChildren(status);
      }
      async function searchPodcasts() {
        if (!query.value.trim() || searchButton.disabled) return;
        searchButton.disabled = true;
        showStatus("Searching...", "text-center p-4 text-text-secondary");
        try {
          const response = await fetch("/api/search", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ query: query.value })
          });
          const data = await response.json();
          if (!response.ok) throw Error(string(record(data).detail ?? "Search failed"));
          const items = list(data, searchResult);
          if (items.length) results.replaceChildren(...items.map(resultCard));
          else showStatus("No results found.", "text-center p-4 text-text-muted");
        } catch (error) {
          showStatus(message(error), "text-danger p-4");
        } finally {
          searchButton.disabled = false;
        }
      }
      searchButton.addEventListener("click", run(searchPodcasts));
      query.addEventListener("keydown", (e) => {
        if (e.key === "Enter") searchButton.click();
      });
      document.addEventListener("DOMContentLoaded", () => {
        function setView(mode) {
          const grid = document.getElementById("podcast-grid");
          if (!grid) return;
          const table = document.getElementById("podcast-table-container");
          if (mode === "list" && table) {
            grid.classList.add("hidden");
            table.classList.remove("hidden");
          } else {
            grid.classList.remove("hidden");
            if (table) table.classList.add("hidden");
            grid.setAttribute("data-view", mode);
          }
          try {
            localStorage.setItem("dashboard-view-mode", mode);
          } catch (e) {
            console.warn("Could not save view preference", e);
          }
          ["grid", "list", "art"].forEach((m) => {
            const btn = document.getElementById(`view-${m}`);
            if (btn) {
              if (m === mode) {
                btn.classList.add("bg-primary-500", "text-on-brand");
                btn.classList.remove("text-text-muted", "hover:bg-ink/[0.1]");
              } else {
                btn.classList.remove("bg-primary-500", "text-on-brand");
                btn.classList.add("text-text-muted", "hover:bg-ink/[0.1]");
              }
            }
          });
        }
        const savedView = localStorage.getItem("dashboard-view-mode") ?? "list";
        setView(savedView);
        ["grid", "list", "art"].forEach((m) => {
          const btn = document.getElementById(`view-${m}`);
          if (btn) {
            btn.addEventListener("click", () => setView(m));
          }
        });
        document.addEventListener("dashboard-library-results-changed", () => {
          setView(localStorage.getItem("dashboard-view-mode") ?? "list");
        });
      });
      function applyFiltersAndSort() {
        const query2 = (document.querySelector("#podcast-search")?.value ?? "").toLowerCase();
        const filter = document.querySelector("#podcast-filter")?.value ?? "all";
        const sort = document.querySelector("#podcast-sort")?.value ?? "alpha";
        let visible = 0;
        for (const [parent, selector] of [
          ["#podcast-grid", ".podcast-card"],
          ["#podcast-table-body", ".podcast-table-row"],
          [".mobile-podcasts", ".mobile-podcast"]
        ]) {
          const container = document.querySelector(parent);
          if (!container) continue;
          const rows = Array.from(container.querySelectorAll(selector));
          rows.forEach((row) => {
            const hidden = !(row.dataset.title ?? "").includes(query2) || filter === "downloaded" && !Number(row.dataset.episodes) || filter === "processing" && !Number(row.dataset.processing) || filter === "recent" && !(Date.parse(row.dataset.recent ?? "") > Date.now() - 7 * 864e5);
            row.style.display = hidden ? "none" : "";
            if (!hidden && selector === ".podcast-card") visible++;
          });
          rows.sort((a, b) => {
            if (sort === "alpha") return (a.dataset.title ?? "").localeCompare(b.dataset.title ?? "");
            if (sort === "recent")
              return (Date.parse(b.dataset.recent ?? "") || 0) - (Date.parse(a.dataset.recent ?? "") || 0);
            const column = sort === "plays" ? "listens" : "episodes";
            return Number(b.dataset[column]) - Number(a.dataset[column]);
          });
          rows.forEach((row) => container.append(row));
        }
        const counter = document.getElementById("podcast-count");
        if (counter) counter.textContent = String(visible) + (visible === 1 ? " podcast" : " podcasts");
      }
      document.getElementById("podcast-search")?.addEventListener("input", applyFiltersAndSort);
      for (const id of ["podcast-filter", "podcast-sort"])
        document.getElementById(id)?.addEventListener("change", applyFiltersAndSort);
      document.addEventListener("library-membership-changed", applyFiltersAndSort);
      document.addEventListener("dashboard-library-results-changed", applyFiltersAndSort);
    }
  });
  require_dashboard();
})();
