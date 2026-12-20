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

  // frontend/theme.ts
  var require_theme = __commonJS({
    "frontend/theme.ts"() {
      var key = "podcast-ad-remover-theme";
      var root = document.documentElement;
      var theme = "dark";
      try {
        if (localStorage.getItem(key) === "light") theme = "light";
      } catch {
      }
      function apply(value) {
        theme = value === "light" ? "light" : "dark";
        root.classList.toggle("dark", theme === "dark");
        root.dataset.theme = theme;
        document.querySelectorAll("[data-theme-toggle]").forEach((button) => {
          button.setAttribute("aria-pressed", String(theme === "light"));
          button.setAttribute(
            "aria-label",
            theme === "light" ? "Switch to dark mode" : "Switch to light mode"
          );
          button.title = theme === "light" ? "Switch to dark mode" : "Switch to light mode";
          const label = button.querySelector("[data-theme-label]");
          if (label) label.textContent = theme === "light" ? "Light mode" : "Dark mode";
        });
      }
      apply(theme);
      document.addEventListener("DOMContentLoaded", () => {
        apply(theme);
        document.querySelectorAll("[data-theme-toggle]").forEach((button) => {
          button.hidden = false;
          button.addEventListener("click", () => {
            apply(theme === "light" ? "dark" : "light");
            try {
              localStorage.setItem(key, theme);
            } catch {
            }
          });
        });
      });
      window.addEventListener("storage", (event) => {
        if (event.key === key || event.key === null) apply(event.newValue);
      });
    }
  });
  require_theme();
})();
