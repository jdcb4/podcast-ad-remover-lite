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

  // frontend/cuda-setup.ts
  var require_cuda_setup = __commonJS({
    "frontend/cuda-setup.ts"() {
      init_contracts();
      var set = (id, text) => {
        const node = document.getElementById(id);
        if (node) node.textContent = text;
      };
      async function refresh() {
        try {
          const response = await fetch("/admin/ai/cuda/status", { credentials: "same-origin" });
          if (!response.ok) throw new Error("Status unavailable");
          const raw = await objectResponse(response);
          const state = {
            phase: string(raw.phase),
            message: string(raw.message ?? ""),
            effective_device: string(raw.effective_device ?? "cpu"),
            effective_compute_type: string(raw.effective_compute_type ?? "float32"),
            downloaded: count(raw.downloaded ?? 0)
          };
          set("cuda-phase", state.phase || "idle");
          set("cuda-message", state.message || "");
          set(
            "cuda-effective",
            `${(state.effective_device || "cpu").toUpperCase()} (${state.effective_compute_type || "float32"})`
          );
          set(
            "cuda-download",
            state.phase === "downloading" ? `${Math.round((state.downloaded || 0) / 1048576)} MB downloaded` : ""
          );
          if (state.phase === "ready")
            set(
              "cuda-message",
              `${state.message} Refresh this page to see the saved device and precision choices.`
            );
        } catch {
          set("cuda-message", "Cannot refresh device status. Retrying…");
        }
      }
      var timer = setInterval(() => {
        void refresh();
      }, 3e3);
      window.addEventListener("pagehide", () => clearInterval(timer), { once: true });
    }
  });
  require_cuda_setup();
})();
