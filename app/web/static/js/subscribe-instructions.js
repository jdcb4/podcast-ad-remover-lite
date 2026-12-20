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
  var init_dom = __esm({
    "frontend/lib/dom.ts"() {
      "use strict";
    }
  });

  // frontend/subscribe-instructions.ts
  var require_subscribe_instructions = __commonJS({
    "frontend/subscribe-instructions.ts"() {
      init_dom();
      function selectFeedUrl() {
        const urlField = byId("feedUrl", HTMLInputElement);
        urlField.removeAttribute("readonly");
        urlField.focus();
        urlField.select();
        urlField.setSelectionRange(0, 99999);
        urlField.setAttribute("readonly", "readonly");
      }
      async function copyUrl() {
        const urlField = byId("feedUrl", HTMLInputElement);
        hideCopyMessages();
        try {
          if ("clipboard" in navigator && window.isSecureContext) {
            await navigator.clipboard.writeText(urlField.value);
            showCopySuccess();
            return;
          }
        } catch (err) {
          console.warn("Clipboard API copy failed:", err);
        }
        selectFeedUrl();
        let copied = false;
        try {
          copied = document.execCommand("copy");
        } catch (err) {
          console.warn("Fallback copy failed:", err);
        }
        if (copied) {
          showCopySuccess();
        } else {
          showCopyFailure();
        }
      }
      function hideCopyMessages() {
        byId("copyFeedback").classList.add("hidden");
        byId("copyError").classList.add("hidden");
      }
      function showCopySuccess() {
        const btnText = byId("btnText");
        const originalText = btnText.innerText;
        const feedback = byId("copyFeedback");
        btnText.innerText = "Copied!";
        feedback.classList.remove("hidden");
        byId("copyError").classList.add("hidden");
        setTimeout(() => {
          btnText.innerText = originalText;
          feedback.classList.add("hidden");
        }, 2e3);
      }
      function showCopyFailure() {
        const btnText = byId("btnText");
        const originalText = btnText.innerText;
        btnText.innerText = "Select";
        byId("copyFeedback").classList.add("hidden");
        byId("copyError").classList.remove("hidden");
        setTimeout(() => {
          btnText.innerText = originalText;
        }, 2e3);
      }
      Object.assign(window, { selectFeedUrl, copyUrl });
    }
  });
  require_subscribe_instructions();
})();
