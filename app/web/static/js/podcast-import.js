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

  // frontend/podcast-import.ts
  var require_podcast_import = __commonJS({
    "frontend/podcast-import.ts"() {
      init_contracts();
      init_dom();
      function item(value) {
        const row = record(value);
        const status = string(row.status);
        if (!["ready", "join", "error", "duplicate", "existing", "added", "joined", "invalid"].includes(
          status
        ))
          throw new Error("Unknown import result");
        return {
          url: string(row.url),
          title: string(row.title ?? ""),
          detail: string(row.detail ?? ""),
          status
        };
      }
      async function post(url, data) {
        const response = await fetch(url, {
          method: "POST",
          body: data,
          headers: { Accept: "application/json" }
        });
        if (response.redirected) throw new Error("Your session expired. Log in again, then retry.");
        const body = await objectResponse(response);
        if (!response.ok)
          throw new Error(
            typeof body.detail === "string" ? body.detail : "Could not read the import. Check the file or feed URLs and retry."
          );
        return body;
      }
      var labels = {
        ready: "New feed — checked when imported",
        join: "Add from library",
        duplicate: "Repeated in this import",
        existing: "Already in My Podcasts",
        added: "Imported",
        joined: "Added from library"
      };
      var eligible = (row) => ["ready", "join", "error"].includes(row.status);
      function renderItems(list2, rows, busy, updateButton) {
        list2.replaceChildren();
        rows.forEach((row) => {
          const li = document.createElement("li");
          const label = document.createElement("label");
          const checkbox = document.createElement("input");
          checkbox.type = "checkbox";
          checkbox.checked = row.selected;
          checkbox.disabled = busy || !eligible(row);
          checkbox.addEventListener("change", () => {
            row.selected = checkbox.checked;
            updateButton();
          });
          const content = document.createElement("span");
          const title = document.createElement("strong");
          title.textContent = row.title || row.url;
          const url = document.createElement("span");
          url.textContent = row.title ? row.url : "";
          const status = document.createElement("span");
          status.className = "import-status";
          status.textContent = labels[row.status] ?? (row.detail || row.status);
          content.append(title, url, status);
          label.append(checkbox, content);
          li.append(label);
          list2.append(li);
        });
      }
      function init() {
        const form = document.getElementById("import-form");
        if (!(form instanceof HTMLFormElement)) return;
        const error = byId("import-error");
        const review = byId("import-review");
        const list2 = byId("import-items");
        const progress = byId("import-progress");
        const start = byId("start-import", HTMLButtonElement);
        const stop = byId("stop-import", HTMLButtonElement);
        let rows = [], busy = false;
        const stopped = () => stop.disabled;
        form.addEventListener("input", () => {
          if (!busy) {
            review.hidden = true;
            rows = [];
          }
        });
        function showError(message2) {
          error.textContent = message2;
          error.hidden = !message2;
        }
        const updateButton = () => {
          const count = rows.filter((row) => row.selected && eligible(row)).length;
          start.textContent = `Import selected (${count})`;
          start.disabled = busy || count === 0;
        };
        const render = () => {
          renderItems(list2, rows, busy, updateButton);
          updateButton();
        };
        const lock = (value) => {
          busy = value;
          for (const input of form.querySelectorAll("button,input,textarea"))
            input.disabled = value;
          list2.setAttribute("aria-busy", String(value));
          stop.hidden = !value;
          start.disabled = value;
        };
        form.addEventListener(
          "submit",
          run(async (event) => {
            event.preventDefault();
            if (busy) return;
            showError("");
            review.hidden = true;
            const data = new FormData(form);
            lock(true);
            stop.hidden = true;
            byId("preview-import").textContent = "Reviewing…";
            try {
              const result = await post("/import/preview", data);
              rows = list(result.items, item).map((row) => ({ ...row, selected: eligible(row) }));
              review.hidden = false;
              progress.textContent = `${rows.length} entries reviewed. Uncheck any feeds you don’t want to add.`;
              byId("import-review-title").focus();
            } catch (err) {
              showError(message(err) || "Unable to review this import. Please retry.");
            } finally {
              lock(false);
              byId("preview-import").textContent = "Review import";
              render();
            }
          })
        );
        stop.addEventListener("click", () => {
          stop.disabled = true;
          stop.textContent = "Stopping after this feed…";
        });
        start.addEventListener(
          "click",
          run(async () => {
            if (busy) return;
            showError("");
            stop.disabled = false;
            lock(true);
            render();
            let completed = 0;
            const selected = rows.filter((row) => row.selected && eligible(row));
            for (const row of selected) {
              if (stopped()) break;
              progress.textContent = `Importing ${completed + 1} of ${selected.length}: ${row.title || row.url}`;
              const data = new FormData();
              data.set("feed_url", row.url);
              try {
                Object.assign(row, item(await post("/import/add", data)), { selected: false });
              } catch (err) {
                row.status = "error";
                row.detail = message(err) || "Could not import this feed. Retry it below.";
              }
              completed += 1;
              render();
            }
            lock(false);
            const wasStopped = stopped();
            stop.disabled = false;
            stop.textContent = "Stop after this feed";
            render();
            const failed = rows.filter((row) => row.status === "error").length;
            progress.textContent = `${wasStopped ? "Stopped" : "Import finished"}. ${completed} feeds checked${failed ? `; ${failed} failed. Retry selected feeds below.` : "."}`;
          })
        );
        window.addEventListener("beforeunload", (event) => {
          if (busy) {
            event.preventDefault();
            event.returnValue = "";
          }
        });
      }
      init();
    }
  });
  require_podcast_import();
})();
