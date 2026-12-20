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

  // frontend/storage.ts
  var require_storage = __commonJS({
    "frontend/storage.ts"() {
      init_contracts();
      init_dom();
      var messages = {
        cancelling: "Finishing the current file before ending the operation.",
        waiting: "Waiting for running episodes to finish. New processing is paused.",
        paused: "Processing stays paused. Resume the operation, or end it to allow processing again.",
        complete: "Operation complete. Processing can continue. Originals are retained unless you chose cleanup."
      };
      function init() {
        const state = document.getElementById("storage-state");
        if (!state) return;
        const active = ["waiting", "copying", "cleaning", "paused", "error"];
        const refresh = async () => {
          try {
            const response = await fetch("/admin/system/storage/status", {
              headers: { Accept: "application/json" }
            });
            if (!response.ok) throw new Error("Status unavailable");
            const raw = await objectResponse(response);
            const s = {
              status: string(raw.status),
              completed: count(raw.completed),
              total: count(raw.total),
              retained: count(raw.retained),
              error: string(raw.error ?? raw.availability_error ?? "")
            };
            state.textContent = s.status.charAt(0).toUpperCase() + s.status.slice(1);
            byId("storage-progress", HTMLProgressElement).max = s.total || 1;
            byId("storage-progress", HTMLProgressElement).value = s.completed;
            byId("storage-count").textContent = `${s.completed} of ${s.total} files complete`;
            byId("storage-job-error").textContent = s.error;
            byId("storage-detail").textContent = messages[s.status === "error" ? "paused" : s.status] ?? "";
            byId("storage-pause").hidden = !["waiting", "copying", "cleaning"].includes(s.status);
            byId("storage-resume").hidden = !["paused", "error"].includes(s.status);
            byId("storage-cancel").hidden = !active.includes(s.status);
            const retained = document.getElementById("storage-retained");
            if (retained) retained.textContent = `${s.retained} local copies recorded`;
          } catch {
            state.textContent = "Cannot refresh progress. Reconnecting; the background operation continues.";
          }
          setTimeout(() => {
            void refresh();
          }, 3e3);
        };
        setTimeout(() => {
          void refresh();
        }, 3e3);
      }
      init();
    }
  });
  require_storage();
})();
