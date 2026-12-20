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

  // frontend/cloud-stt.ts
  var require_cloud_stt = __commonJS({
    "frontend/cloud-stt.ts"() {
      init_dom();
      var provider = byId("stt-provider", HTMLSelectElement);
      var model = byId("stt-model", HTMLInputElement);
      var route = byId("stt-route", HTMLInputElement);
      var models = {
        openrouter: [
          "openai/whisper-large-v3-turbo",
          "openai/whisper-large-v3",
          "microsoft/mai-transcribe-2.5",
          "qwen/qwen3-asr-0.6b"
        ],
        openai: ["whisper-1", "gpt-4o-transcribe-diarize"],
        gemini: ["gemini-3.8-flash", "gemini-3.6-flash", "gemini-3.1-flash-lite"]
      };
      var descriptions = {
        openrouter: "A provider slug pins one route without fallback. Leave it empty to allow automatic routing and variable pricing.",
        openai: "Only the listed models are enabled for timed transcription.",
        gemini: "Experimental. Choose a Gemini audio model with structured JSON output. Generated timestamps can drift."
      };
      function update(reset) {
        const key = provider.value;
        if (key !== "openai" && key !== "gemini" && key !== "openrouter")
          throw new Error("Unknown provider");
        const choices = models[key];
        if (!choices) throw new Error("Missing models");
        byId("stt-models").replaceChildren(...choices.map((id) => new Option(id, id)));
        byId("stt-route-row").hidden = provider.value !== "openrouter";
        route.disabled = provider.value !== "openrouter";
        byId("stt-help").textContent = descriptions[key];
        if (reset) {
          model.value = choices[0];
          route.value = provider.value === "openrouter" ? "deepinfra" : "";
        }
      }
      provider.addEventListener("change", () => update(true));
      model.addEventListener("change", () => {
        if (model.value !== models.openrouter?.[0] && route.value === "deepinfra") route.value = "";
      });
      update(false);
    }
  });
  require_cloud_stt();
})();
