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

  // frontend/logs.ts
  var require_logs = __commonJS({
    "frontend/logs.ts"() {
      init_dom();
      var logContent = byId("log_content");
      var logContainer = byId("log_container");
      var filterInput = byId("log_filter", HTMLInputElement);
      var levelSelect = byId("log_level", HTMLSelectElement);
      var autoRefreshCheckbox = byId("auto_refresh", HTMLInputElement);
      var countdownSpan = byId("countdown");
      var originalContent = logContent.textContent;
      var refreshInterval = 10;
      var countdown = refreshInterval;
      var intervalId = null;
      function highlightLog(line) {
        const el = document.createElement("span");
        el.textContent = line;
        if (line.includes("Application startup") || line.includes("Started server") || line.includes("running on"))
          el.className = "log-startup";
        else if (line.includes("Shutting down") || line.includes("shutdown") || line.includes("Finished server"))
          el.className = "log-shutdown";
        else if (line.includes("ERROR")) el.className = "log-error";
        else if (line.includes("WARNING")) el.className = "log-warning";
        else if (line.includes("AUTH")) el.className = "log-auth";
        return el;
      }
      function filterLogs() {
        const filterText = filterInput.value.toLowerCase();
        const level = levelSelect.value;
        const lines = originalContent.split("\n");
        const filtered = lines.filter((line) => {
          if (filterText && !line.toLowerCase().includes(filterText)) return false;
          if (level && !line.includes(level)) return false;
          return true;
        });
        logContent.replaceChildren();
        for (const line of filtered) {
          if (logContent.firstChild) logContent.append("\n");
          logContent.append(highlightLog(line));
        }
      }
      function scrollToBottom() {
        logContainer.scrollTop = logContainer.scrollHeight;
      }
      var copy = byId("copy-logs", HTMLButtonElement);
      copy.addEventListener(
        "click",
        run(async () => {
          try {
            await navigator.clipboard.writeText(logContent.innerText);
            const previous = Array.from(copy.childNodes);
            copy.textContent = "✓ Copied!";
            copy.disabled = true;
            setTimeout(() => {
              copy.replaceChildren(...previous);
              copy.disabled = false;
            }, 2e3);
          } catch {
            appToast("Failed to copy logs.", { type: "error" });
          }
        })
      );
      var refreshing = false;
      var refreshLogs = run(async () => {
        if (refreshing) return;
        refreshing = true;
        try {
          const response = await fetch(window.location.href);
          if (!response.ok || response.redirected) throw Error("Logs unavailable");
          const doc = new DOMParser().parseFromString(await response.text(), "text/html");
          const updated = doc.getElementById("log_content");
          if (!updated) throw Error("Missing log content");
          originalContent = updated.textContent;
          filterLogs();
          scrollToBottom();
        } catch {
          appToast("Log refresh failed.", { type: "error" });
        } finally {
          refreshing = false;
          countdown = refreshInterval;
        }
      });
      byId("refresh-logs").addEventListener("click", refreshLogs);
      byId("logs-bottom").addEventListener("click", scrollToBottom);
      function startAutoRefresh() {
        if (intervalId) clearInterval(intervalId);
        countdown = refreshInterval;
        countdownSpan.textContent = countdown + "s";
        intervalId = setInterval(() => {
          countdown--;
          countdownSpan.textContent = countdown + "s";
          if (countdown <= 0 && !refreshing) byId("refresh-logs").click();
        }, 1e3);
      }
      function stopAutoRefresh() {
        if (intervalId) {
          clearInterval(intervalId);
          intervalId = null;
        }
        countdownSpan.textContent = "--";
      }
      filterInput.addEventListener("input", filterLogs);
      levelSelect.addEventListener("change", filterLogs);
      autoRefreshCheckbox.addEventListener("change", function() {
        if (this.checked) {
          startAutoRefresh();
        } else {
          stopAutoRefresh();
        }
      });
      if (autoRefreshCheckbox.checked) startAutoRefresh();
      filterLogs();
      scrollToBottom();
    }
  });
  require_logs();
})();
