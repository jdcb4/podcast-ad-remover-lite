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

  // frontend/transcript.ts
  var require_transcript = __commonJS({
    "frontend/transcript.ts"() {
      init_dom();
      function copyTranscript() {
        const text = byId("transcript-content").innerText;
        if (!("clipboard" in navigator)) {
          appToast("Failed to copy transcript.", { type: "error" });
          return;
        }
        navigator.clipboard.writeText(text).then(() => {
          appToast("Transcript copied to clipboard.", { type: "success" });
        }).catch(() => {
          appToast("Failed to copy transcript.", { type: "error" });
        });
      }
      Object.assign(window, { copyTranscript });
    }
  });
  require_transcript();
})();
