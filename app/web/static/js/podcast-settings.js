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

  // frontend/podcast-settings.ts
  var require_podcast_settings = __commonJS({
    "frontend/podcast-settings.ts"() {
      function snapshot(form) {
        return JSON.stringify(
          [...form.elements].filter(
            (e) => e instanceof HTMLInputElement || e instanceof HTMLSelectElement || e instanceof HTMLTextAreaElement
          ).filter((e) => e.name).map((e) => [
            e.name,
            e instanceof HTMLInputElement && e.type === "checkbox" ? e.checked : e.value,
            e.disabled
          ])
        );
      }
      function init() {
        const root = document.getElementById("podcast-settings-workspace");
        if (!root) return;
        const form = document.getElementById("podcast-settings-form");
        if (!(form instanceof HTMLFormElement)) return;
        const mobile = matchMedia("(max-width: 700px)");
        const groups = [...root.querySelectorAll(".podcast-setting-group")], tabs = [...root.querySelectorAll("[role=tab]")], panels = [...root.querySelectorAll("[data-panel]")];
        let active = "processing";
        const original = snapshot(form);
        const summaries = () => {
          groups.forEach((group) => {
            const toggle = group.querySelector("[data-inheritance-toggle]"), summary = group.querySelector("[data-group-summary]");
            if (!toggle || !summary) return;
            const mode = toggle.checked ? "Global defaults" : "Custom settings";
            summary.textContent = group.querySelector("[name=keep_whole_show]")?.checked ? "Keep whole show" : mode;
          });
          const dirty = snapshot(form) !== original, bar = root.querySelector(".podcast-save-bar");
          const save = bar?.querySelector("button");
          if (save) save.disabled = !dirty;
          const status = bar?.querySelector("[role=status]");
          if (status) status.style.visibility = dirty ? "visible" : "hidden";
        };
        const layout = () => {
          tabs.forEach((t) => {
            t.setAttribute("aria-selected", String(t.dataset.tab === active));
            t.tabIndex = t.dataset.tab === active ? 0 : -1;
          });
          panels.forEach((p) => {
            p.hidden = !mobile.matches && p.dataset.panel !== active;
            if (mobile.matches) {
              p.removeAttribute("role");
              p.removeAttribute("aria-labelledby");
            } else {
              p.setAttribute("role", "tabpanel");
              p.setAttribute("aria-labelledby", "settings-tab-" + p.dataset.panel);
            }
          });
          groups.forEach((g) => {
            const heading = g.querySelector(":scope > summary");
            if (!heading) return;
            if (mobile.matches) {
              heading.removeAttribute("role");
              heading.removeAttribute("aria-level");
              heading.removeAttribute("tabindex");
            } else {
              heading.setAttribute("role", "heading");
              heading.setAttribute("aria-level", "3");
              heading.tabIndex = -1;
            }
          });
          if (mobile.matches) {
            groups.forEach((g) => g.open = false);
          } else {
            groups.forEach((g) => g.open = true);
          }
        };
        tabs.forEach((tab, index) => {
          tab.addEventListener("click", () => {
            active = tab.dataset.tab ?? active;
            layout();
          });
          tab.addEventListener("keydown", (e) => {
            let target;
            if (e.key === "ArrowRight") target = (index + 1) % tabs.length;
            if (e.key === "ArrowLeft") target = (index + tabs.length - 1) % tabs.length;
            if (e.key === "Home") target = 0;
            if (e.key === "End") target = tabs.length - 1;
            if (target !== void 0) {
              e.preventDefault();
              tabs[target]?.click();
              tabs[target]?.focus();
            }
          });
        });
        groups.forEach((group) => {
          group.querySelector(":scope > summary")?.addEventListener("click", (event) => {
            if (!mobile.matches) event.preventDefault();
          });
          group.addEventListener("toggle", () => {
            if (!mobile.matches) {
              group.open = true;
              return;
            }
            if (group.open)
              groups.forEach((other) => {
                if (other !== group) other.open = false;
              });
          });
        });
        root.addEventListener("input", summaries);
        root.addEventListener("change", summaries);
        root.addEventListener(
          "invalid",
          (event) => {
            if (!(event.target instanceof Element)) return;
            const group = event.target.closest(".podcast-setting-group");
            if (group) {
              active = group.dataset.settingsTab ?? active;
              layout();
              group.open = true;
            }
          },
          true
        );
        mobile.addEventListener("change", layout);
        root.classList.add("settings-enhanced");
        layout();
        summaries();
      }
      init();
    }
  });
  require_podcast_settings();
})();
