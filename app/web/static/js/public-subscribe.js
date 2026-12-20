// Generated from frontend/ by npm run build:browser.
"use strict";
(() => {
  var __getOwnPropNames = Object.getOwnPropertyNames;
  var __commonJS = (cb, mod) => function __require() {
    try {
      return mod || (0, cb[__getOwnPropNames(cb)[0]])((mod = { exports: {} }).exports, mod), mod.exports;
    } catch (e) {
      throw mod = 0, e;
    }
  };

  // frontend/public-subscribe.ts
  var require_public_subscribe = __commonJS({
    "frontend/public-subscribe.ts"() {
      (function() {
        const search = document.getElementById("public-podcast-search");
        const cards = Array.from(document.querySelectorAll(".public-podcast-card"));
        const count = document.getElementById("public-podcast-count");
        if (!(search instanceof HTMLInputElement) || !count) return;
        search.addEventListener("input", function() {
          const term = this.value.trim().toLowerCase();
          let visible = 0;
          cards.forEach((card) => {
            const match = !term || (card.dataset.title ?? "").includes(term);
            card.style.display = match ? "" : "none";
            if (match) visible++;
          });
          count.textContent = visible + " podcast" + (visible === 1 ? "" : "s");
        });
      })();
    }
  });
  require_public_subscribe();
})();
