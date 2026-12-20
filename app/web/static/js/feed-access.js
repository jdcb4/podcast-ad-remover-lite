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

  // frontend/feed-access.ts
  var require_feed_access = __commonJS({
    "frontend/feed-access.ts"() {
      init_dom();
      var form = byId("feed-access-form", HTMLFormElement);
      var authEnabled = form.dataset.authEnabled === "true";
      form.addEventListener("submit", validateFeedAuth);
      var feedAuthCheckbox = byId("enable_feed_auth", HTMLInputElement);
      var feedAuthContainer = document.getElementById("feed_auth_container");
      var feedAuthIntegrated = document.getElementById("feed_auth_integrated");
      var feedAuthStandalone = document.getElementById("feed_auth_standalone");
      function updateFeedAuthVisibility() {
        if (!feedAuthContainer) return;
        feedAuthContainer.style.display = feedAuthCheckbox.checked ? "block" : "none";
        if (!feedAuthCheckbox.checked) return;
        if (feedAuthIntegrated) feedAuthIntegrated.style.display = authEnabled ? "flex" : "none";
        if (feedAuthStandalone) feedAuthStandalone.style.display = authEnabled ? "none" : "grid";
      }
      function validateFeedAuth(event) {
        if (!feedAuthCheckbox.checked || authEnabled) return;
        const user = byId("feed_username", HTMLInputElement).value.trim();
        const pass = byId("feed_password", HTMLInputElement).value;
        const hasExistingPass = byId("feed_password", HTMLInputElement).dataset.passwordConfigured === "true";
        if (!user || !pass && !hasExistingPass) {
          appToast(
            "Standalone feed protection requires both a username and password. Your changes have not been saved.",
            { type: "warning", timeout: 7e3 }
          );
          event.preventDefault();
        }
      }
      feedAuthCheckbox.addEventListener("change", updateFeedAuthVisibility);
      updateFeedAuthVisibility();
    }
  });
  require_feed_access();
})();
