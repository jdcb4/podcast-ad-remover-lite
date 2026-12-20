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

  // frontend/podcast-titles.ts
  var require_podcast_titles = __commonJS({
    "frontend/podcast-titles.ts"() {
      init_dom();
      var example = byId("podcast-title-example");
      var fields = ["prefix", "suffix"].map((kind) => ({
        kind,
        toggle: byId(`podcast_title_${kind}_enabled`, HTMLInputElement),
        input: byId(`podcast_title_${kind}`, HTMLInputElement)
      }));
      function update() {
        let title = "The Rest is History";
        fields.forEach(({ kind, toggle, input }) => {
          input.disabled = !toggle.checked;
          input.required = toggle.checked;
          const value = input.value;
          const invalid = /[<>\p{C}\u2028\u2029]/u.test(value);
          input.setCustomValidity(
            toggle.checked && (invalid || !value.trim()) ? "Enter a single line of plain text without markup or control characters." : ""
          );
          if (!toggle.checked || !value.trim()) return;
          if (kind === "prefix") title = value + (/\s$/u.test(value) ? "" : " ") + title;
          else title += (/^\s/u.test(value) ? "" : " ") + value;
        });
        example.textContent = title;
      }
      fields.forEach(({ toggle, input }) => {
        toggle.addEventListener("change", update);
        input.addEventListener("input", update);
      });
      update();
    }
  });
  require_podcast_titles();
})();
