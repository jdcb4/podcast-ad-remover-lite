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
  function flag(value) {
    if (typeof value !== "boolean") throw new Error("Expected true or false");
    return value;
  }
  function count(value) {
    if (typeof value !== "number" || !Number.isSafeInteger(value) || value < 0)
      throw new Error("Expected a non-negative integer");
    return value;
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
  function message(error) {
    return error instanceof Error ? error.message : "Unexpected error";
  }
  var init_dom = __esm({
    "frontend/lib/dom.ts"() {
      "use strict";
    }
  });

  // frontend/episodes.ts
  var require_episodes = __commonJS({
    "frontend/episodes.ts"() {
      init_contracts();
      init_dom();
      var rawPage = record(JSON.parse(byId("episode-page-data").textContent));
      var episodePage = {
        offset: count(rawPage.offset),
        pageSize: count(rawPage.pageSize),
        subscriptionId: count(rawPage.subscriptionId),
        total: count(rawPage.total),
        canManage: flag(rawPage.canManage),
        hasProcessing: flag(rawPage.hasProcessing)
      };
      var currentOffset = episodePage.offset;
      var pageSize = episodePage.pageSize;
      var subscriptionId = episodePage.subscriptionId;
      var isLoading = false;
      var totalEpisodes = episodePage.total;
      var currentSearchTerm = "";
      var searchDebounceTimer;
      var currentFilter = localStorage.getItem("episode-filter-preference") ?? "all";
      var pageRequest = null;
      var pageSequence = 0;
      var retryReset = false;
      function applyEpisodePage(grid, count2, data, reset) {
        const selected = new Set(
          Array.from(
            document.querySelectorAll(".episode-checkbox:checked"),
            (cb) => cb.getAttribute("value")
          )
        );
        if (reset) grid.replaceChildren();
        grid.insertAdjacentHTML("beforeend", data.html);
        formatEpisodeDates(grid);
        currentOffset = (reset ? 0 : currentOffset) + data.episodes.length;
        totalEpisodes = data.total;
        retryReset = false;
        if (!currentOffset)
          grid.innerHTML = '<p class="col-span-full card p-6">No episodes match these filters. Try another filter or search.</p>';
        for (const checkbox of grid.querySelectorAll(".episode-checkbox"))
          if (checkbox instanceof HTMLInputElement) checkbox.checked = selected.has(checkbox.value);
        updateBatchActions();
        if (count2) count2.textContent = `Showing ${currentOffset} of ${totalEpisodes} matching episodes`;
        const more = document.getElementById("load-more-container");
        if (more) more.style.display = data.has_more ? "flex" : "none";
        const moreCount = document.getElementById("load-more-count");
        if (moreCount) moreCount.textContent = `${currentOffset} of ${totalEpisodes}`;
      }
      async function fetchEpisodePage(reset = false) {
        if (isLoading && !reset) return;
        if (pageRequest) pageRequest.abort();
        const controller = new AbortController();
        pageRequest = controller;
        const sequence = ++pageSequence;
        isLoading = true;
        const grid = byId("episodes-grid");
        const count2 = document.getElementById("episode-count");
        const button = document.querySelector("#load-more-btn");
        grid.setAttribute("aria-busy", "true");
        if (button) button.disabled = true;
        if (count2) count2.textContent = "Loading episodes…";
        const params = new URLSearchParams({
          limit: String(pageSize),
          offset: String(reset ? 0 : currentOffset),
          search: currentSearchTerm,
          filter: currentFilter
        });
        try {
          const response = await fetch(`/api/subscriptions/${subscriptionId}/episodes?${params}`, {
            signal: controller.signal,
            headers: { Accept: "application/json" }
          });
          if (!response.ok || !response.headers.get("content-type")?.includes("application/json"))
            throw new Error("Could not load episodes. Please retry.");
          const data = await response.json();
          if (sequence !== pageSequence) return;
          validateEpisodePage(data);
          applyEpisodePage(grid, count2, data, reset);
        } catch (error) {
          if (!controller.signal.aborted && sequence === pageSequence) {
            retryReset = reset;
            if (count2)
              count2.textContent = "Could not load episodes. Your current results are kept. Use Load more to retry.";
            appToast(message(error), { type: "error" });
            const more = document.getElementById("load-more-container");
            if (more) more.style.display = "flex";
          }
        } finally {
          if (sequence === pageSequence) {
            isLoading = false;
            grid.setAttribute("aria-busy", "false");
            if (button) button.disabled = false;
          }
        }
      }
      function loadMoreEpisodes() {
        return fetchEpisodePage(retryReset);
      }
      function performServerSearch(term) {
        currentSearchTerm = term.trim();
        return fetchEpisodePage(true);
      }
      document.addEventListener("DOMContentLoaded", () => {
        const input = document.querySelector("#episode-search");
        input?.addEventListener("input", () => {
          clearTimeout(searchDebounceTimer);
          pageRequest?.abort();
          ++pageSequence;
          currentSearchTerm = input.value.trim();
          searchDebounceTimer = setTimeout(() => {
            fetchEpisodePage(true).catch(() => console.error("Episode search failed"));
          }, 300);
        });
      });
      function updateBatchActions() {
        const checkboxes = document.querySelectorAll(".episode-checkbox:checked");
        const toolbar = document.getElementById("batch-actions");
        const countEl = document.getElementById("batch-count");
        if (checkboxes.length > 0) {
          if (toolbar) {
            toolbar.style.display = "flex";
            toolbar.getBoundingClientRect();
            toolbar.style.opacity = "1";
            toolbar.style.pointerEvents = "auto";
            toolbar.style.transform = "translateY(0)";
          }
          if (countEl) countEl.textContent = checkboxes.length + " selected";
        } else {
          if (toolbar) {
            toolbar.style.opacity = "0";
            toolbar.style.transform = "translateY(20px)";
            toolbar.style.pointerEvents = "none";
            setTimeout(() => {
              if (document.querySelectorAll(".episode-checkbox:checked").length === 0) {
                toolbar.style.display = "none";
              }
            }, 300);
          }
        }
      }
      function selectAllEpisodes() {
        const visibleCards = document.querySelectorAll(".episode-card:not(.hidden)");
        visibleCards.forEach((card) => {
          const cb = card.querySelector(".episode-checkbox");
          if (cb) cb.checked = true;
        });
        updateBatchActions();
      }
      function clearSelection() {
        document.querySelectorAll(".episode-checkbox:checked").forEach((cb) => cb.checked = false);
        updateBatchActions();
      }
      async function managementRequest(url, method = "POST") {
        const response = await fetch(url, { method, headers: { Accept: "application/json" } });
        let data;
        try {
          data = await objectResponse(response);
        } catch {
          throw new Error(
            "Session expired or an unexpected response was received. Reload and try again."
          );
        }
        if (!response.ok || ["ignored", "error", "failed"].includes(string(data.status)))
          throw new Error(string(data.detail ?? data.reason ?? `Request failed (${response.status})`));
        return data;
      }
      async function batchAction(action) {
        const ids = Array.from(
          document.querySelectorAll(".episode-checkbox:checked"),
          (cb) => cb.value
        );
        if (!ids.length || !await appConfirm(
          `${action === "ignore" ? "Ignore and remove files for" : "Reprocess"} ${ids.length} episode(s)?`,
          { danger: action === "ignore" }
        ))
          return;
        let completed = 0;
        const failed = [];
        for (const id of ids) {
          try {
            await managementRequest(`/api/episodes/${id}/${action}`);
            const checkbox = document.querySelector(`.episode-checkbox[value="${id}"]`);
            if (checkbox) checkbox.checked = false;
            completed++;
          } catch (error) {
            failed.push(`${id}: ${message(error)}`);
          }
        }
        appToast(
          `${completed} succeeded; ${failed.length} failed.${failed.length ? " Failed items remain selected. " + failed.join("; ") : ""}`,
          { type: failed.length ? "error" : "success", timeout: 1e4 }
        );
        if (failed.length) updateBatchActions();
        else await fetchEpisodePage(true);
      }
      function batchReprocess() {
        return batchAction("reprocess");
      }
      function batchDelete() {
        return batchAction("ignore");
      }
      function filterEpisodes(filter) {
        currentFilter = filter ?? localStorage.getItem("episode-filter-preference") ?? "all";
        localStorage.setItem("episode-filter-preference", currentFilter);
        document.querySelectorAll("#episode-filters .filter-btn").forEach((button) => {
          const active = button.dataset.filter === currentFilter;
          button.classList.toggle("badge-info", active);
          button.classList.toggle("badge-soft", !active);
          button.setAttribute("aria-pressed", String(active));
        });
        return fetchEpisodePage(true);
      }
      function toggleProcessingSettings(button) {
        const panel = document.getElementById("settings-form");
        if (!panel) return;
        const expanded = panel.classList.toggle("hidden") === false;
        button.setAttribute("aria-expanded", String(expanded));
      }
      function formatEpisodeDates(root = document) {
        window.AppLocalTime?.hydrate(root);
      }
      function toggleDescription(id) {
        const card = document.getElementById("card-" + id);
        if (card) {
          const expanded = card.classList.toggle("expanded");
          card.querySelector("[data-description-toggle]")?.setAttribute("aria-expanded", String(expanded));
          card.querySelector("[id^=episode-description-]")?.classList.toggle("expanded", expanded);
        }
      }
      async function episodeAction(id, url, message2, confirmation, method = "POST", danger = false) {
        if (!await appConfirm(confirmation, { danger })) return;
        const card = document.getElementById(`card-${id}`);
        card?.setAttribute("aria-busy", "true");
        try {
          await managementRequest(url, method);
          appToast(message2, { type: "success" });
          await fetchEpisodePage(true);
        } catch (error) {
          appToast(message(error), { type: "error" });
        } finally {
          card?.setAttribute("aria-busy", "false");
        }
      }
      function deleteEpisode(id) {
        return episodeAction(
          id,
          `/api/episodes/${id}`,
          "Episode ignored and file removal requested.",
          "Ignore this episode and remove its local files?",
          "DELETE",
          true
        );
      }
      function downloadEpisode(id) {
        return episodeAction(
          id,
          `/episodes/${id}/download`,
          "Download queued.",
          "Download and process this episode?"
        );
      }
      function showActionSheet(e, episodeId, hasTranscript, hasReport) {
        if (!Number.isSafeInteger(episodeId)) return;
        e.stopPropagation();
        const sheet = byId("action-sheet", HTMLDialogElement);
        const content = byId("action-sheet-content");
        let html = "";
        if (hasTranscript) {
          html += `<a href="/episodes/${episodeId}/transcript" class="block w-full text-left px-4 py-3 text-sm font-semibold text-text-secondary hover:text-text-primary hover:bg-ink/5 rounded-xl flex items-center gap-3">
                <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M9 12h6m-6 4h6m2 5H7a2 2 0 01-2-2V5a2 2 0 012-2h5.586a1 1 0 01.707.293l5.414 5.414a1 1 0 01.293.707V19a2 2 0 01-2 2z"></path></svg>
                View Transcript
            </a>`;
        }
        if (hasReport) {
          html += `<a href="/artifacts/report/${episodeId}" target="_blank" class="block w-full text-left px-4 py-3 text-sm font-semibold text-text-secondary hover:text-text-primary hover:bg-ink/5 rounded-xl flex items-center gap-3">
                <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M9 17v-2m3 2v-4m3 4v-6m2 10H7a2 2 0 01-2-2V5a2 2 0 012-2h5.586a1 1 0 01.707.293l5.414 5.414a1 1 0 01.293.707V19a2 2 0 01-2 2z"></path></svg>
                View Report
            </a>`;
        }
        if (episodePage.canManage) {
          const status = document.getElementById(`card-${episodeId}`)?.dataset.status;
          if (["pending", "processing", "rate_limited"].includes(status ?? "")) {
            html += `<button onclick="closeActionSheet(); cancelEpisode(${episodeId})" class="w-full text-left px-4 py-3 text-sm font-semibold hover:bg-ink/5 rounded-xl">Cancel processing</button>`;
          }
          html += `<button onclick="closeActionSheet(); processEpisode(${episodeId}, false)" class="w-full text-left px-4 py-3 text-sm font-semibold text-text-secondary hover:text-text-primary hover:bg-ink/5 rounded-xl flex items-center gap-3">
            <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M4 4v5h.582m15.356 2A8.001 8.001 0 004.582 9m0 0H9m11 11v-5h-.581m0 0a8.003 8.003 0 01-15.357-2m15.357 2H15"></path></svg>
            Full Reprocess
        </button>`;
          if (hasTranscript) {
            html += `<button onclick="closeActionSheet(); processEpisode(${episodeId}, true)" class="w-full text-left px-4 py-3 text-sm font-semibold text-text-secondary hover:text-text-primary hover:bg-ink/5 rounded-xl flex items-center gap-3">
                <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M4 4v5h.582m15.356 2A8.001 8.001 0 004.582 9m0 0H9m11 11v-5h-.581m0 0a8.003 8.003 0 01-15.357-2m15.357 2H15"></path></svg>
                Reprocess (Keep Transcript)
            </button>`;
          }
          html += `<button onclick="closeActionSheet(); deleteEpisode(${episodeId})" class="w-full text-left px-4 py-3 text-sm font-semibold text-danger hover:bg-red-500/10 rounded-xl flex items-center gap-3">
            <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M19 7l-.867 12.142A2 2 0 0116.138 21H7.862a2 2 0 01-1.995-1.858L5 7m5 4v6m4-6v6m1-10V4a1 1 0 00-1-1h-4a1 1 0 00-1 1v3M4 7h16"></path></svg>
            Ignore Episode and Remove Files
        </button>`;
        }
        content.innerHTML = html;
        sheet.classList.remove("hidden");
        sheet.showModal();
      }
      function closeActionSheet() {
        const sheet = byId("action-sheet", HTMLDialogElement);
        sheet.close();
        sheet.classList.add("hidden");
      }
      async function checkNow(id) {
        if (!await appConfirm("Check for new episodes now?")) return;
        try {
          await managementRequest(`/api/subscriptions/${id}/check`);
          appToast("Feed check triggered.", { type: "success" });
          await fetchEpisodePage(true);
        } catch (error) {
          appToast(message(error), { type: "error" });
        }
      }
      function processEpisode(id, skipTranscription) {
        return episodeAction(
          id,
          `/api/episodes/${id}/reprocess?skip_transcription=${Boolean(skipTranscription)}`,
          "Processing queued. Previous audio remains available.",
          "Reprocess using the current settings?"
        );
      }
      function cancelEpisode(id) {
        return episodeAction(
          id,
          `/api/episodes/${id}/cancel`,
          "Cancellation requested. Published audio is retained.",
          "Cancel processing for this episode?"
        );
      }
      async function deleteSubscription(id) {
        if (!await appConfirm(
          "Delete this subscription and all local files for its episodes? This removes the subscription from the app.",
          { danger: true }
        ))
          return;
        const res = await fetch(`/api/subscriptions/${id}`, { method: "DELETE" });
        if (res.ok) window.location.href = "/";
        else appToast("Failed to delete subscription.", { type: "error" });
      }
      if (episodePage.hasProcessing) {
        (function() {
          const toggle = byId("auto-refresh-toggle", HTMLInputElement);
          const intervalInput = byId("refresh-interval", HTMLInputElement);
          const countdownDisplay = byId("refresh-countdown");
          const savedInterval = localStorage.getItem("episodes-refresh-interval");
          const savedToggle = localStorage.getItem("episodes-refresh-enabled");
          if (savedInterval) intervalInput.value = savedInterval;
          if (savedToggle !== null) toggle.checked = savedToggle === "true";
          let timeLeft = parseInt(intervalInput.value);
          let intervalId;
          function updateCountdown() {
            if (!toggle.checked) return;
            timeLeft--;
            if (timeLeft <= 0) {
              localStorage.setItem("episodes-refresh-enabled", String(toggle.checked));
              localStorage.setItem("episodes-refresh-interval", intervalInput.value);
              fetchEpisodePage(true).catch(() => console.error("episodes: fetchEpisodePage failed"));
              timeLeft = Number(intervalInput.value) || 30;
            } else {
              countdownDisplay.textContent = timeLeft + "s";
            }
          }
          function startTimer() {
            if (intervalId) clearInterval(intervalId);
            timeLeft = parseInt(intervalInput.value);
            if (isNaN(timeLeft) || timeLeft < 5) timeLeft = 5;
            countdownDisplay.textContent = timeLeft + "s";
            if (toggle.checked) {
              countdownDisplay.classList.remove("bg-ink/5", "text-text-muted");
              countdownDisplay.classList.add("bg-primary-500/20", "text-link");
              intervalId = setInterval(updateCountdown, 1e3);
            } else {
              countdownDisplay.textContent = "Off";
              countdownDisplay.classList.remove("bg-primary-500/20", "text-link");
              countdownDisplay.classList.add("bg-ink/5", "text-text-muted");
            }
          }
          toggle.onchange = function() {
            localStorage.setItem("episodes-refresh-enabled", String(toggle.checked));
            startTimer();
          };
          intervalInput.onchange = function() {
            let val = parseInt(intervalInput.value);
            if (isNaN(val) || val < 5) {
              val = 5;
              intervalInput.value = "5";
            }
            if (val > 300) {
              val = 300;
              intervalInput.value = "300";
            }
            localStorage.setItem("episodes-refresh-interval", String(val));
            startTimer();
          };
          startTimer();
        })();
      }
      document.addEventListener("DOMContentLoaded", () => {
        function setEpisodeView(mode) {
          const grid = document.getElementById("episodes-grid");
          if (!grid) return;
          grid.setAttribute("data-view", mode);
          try {
            localStorage.setItem("episodes-view-mode-v4", mode);
          } catch {
          }
          ["grid", "list"].forEach((m) => {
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
        const savedView = localStorage.getItem("episodes-view-mode-v4") ?? "grid";
        setEpisodeView(savedView);
        ["grid", "list"].forEach((m) => {
          const btn = document.getElementById(`view-${m}`);
          if (btn) {
            btn.addEventListener("click", () => setEpisodeView(m));
          }
        });
        const toolbar = document.getElementById("batch-actions");
        if (toolbar) {
          document.body.appendChild(toolbar);
        }
      });
      document.addEventListener("DOMContentLoaded", () => {
        const sheet = byId("action-sheet", HTMLDialogElement);
        if (currentFilter !== "all")
          filterEpisodes(currentFilter).catch(() => console.error("episodes: filterEpisodes failed"));
        sheet.addEventListener("cancel", (event) => {
          event.preventDefault();
          closeActionSheet();
        });
      });
      function validateEpisodePage(value) {
        const data = record(value);
        if (!Array.isArray(data.episodes) || typeof data.html !== "string" || typeof data.total !== "number" || !Number.isSafeInteger(data.total) || data.total < data.episodes.length || typeof data.has_more !== "boolean")
          throw new Error("Invalid episode response.");
      }
      Object.assign(window, {
        deleteEpisode,
        downloadEpisode,
        processEpisode,
        cancelEpisode,
        performServerSearch,
        loadMoreEpisodes,
        checkNow,
        toggleDescription,
        toggleProcessingSettings,
        deleteSubscription,
        showActionSheet,
        closeActionSheet,
        filterEpisodes,
        updateBatchActions,
        clearSelection,
        selectAllEpisodes,
        batchDelete,
        batchReprocess
      });
    }
  });
  require_episodes();
})();
