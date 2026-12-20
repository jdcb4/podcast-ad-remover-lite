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
  function target(event) {
    return event.target instanceof Element ? event.target : null;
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

  // frontend/subscription-help.ts
  var require_subscription_help = __commonJS({
    "frontend/subscription-help.ts"() {
      init_dom();
      function init() {
        const overlay = document.getElementById("subscription-help-overlay");
        const input = document.getElementById("subscription-help-url");
        const closeButton = document.getElementById("subscription-help-close");
        const copyButton = document.getElementById("subscription-help-copy");
        const copyStatus = document.getElementById("subscription-help-copy-status");
        let previousFocus = null;
        if (!overlay || !(input instanceof HTMLInputElement) || !closeButton || !copyButton || !copyStatus)
          return;
        const closeDialog = () => {
          overlay.classList.add("hidden");
          copyStatus.textContent = "";
          if (previousFocus && typeof previousFocus.focus === "function") previousFocus.focus();
        };
        const openDialog = (link) => {
          previousFocus = link;
          input.value = link.dataset.feedUrl ?? "";
          copyStatus.textContent = "";
          overlay.classList.remove("hidden");
          copyButton.focus();
        };
        const copyFeedUrl = async () => {
          let copied = false;
          try {
            await navigator.clipboard.writeText(input.value);
            copied = true;
          } catch {
            input.select();
            copied = document.execCommand("copy");
          }
          copyStatus.textContent = copied ? "Feed URL copied." : "Could not copy automatically. Select the URL and copy it manually.";
        };
        document.addEventListener("click", (event) => {
          const link = target(event)?.closest("[data-subscription-help]");
          if (!link) return;
          event.preventDefault();
          openDialog(link);
        });
        closeButton.addEventListener("click", closeDialog);
        copyButton.addEventListener("click", run(copyFeedUrl));
        overlay.addEventListener("click", (event) => {
          if (event.target === overlay) closeDialog();
        });
        document.addEventListener("keydown", (event) => {
          if (event.key === "Escape" && !overlay.classList.contains("hidden")) closeDialog();
        });
      }
      init();
    }
  });
  require_subscription_help();
})();
