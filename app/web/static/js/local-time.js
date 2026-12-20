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

  // frontend/local-time.ts
  var require_local_time = __commonJS({
    "frontend/local-time.ts"() {
      function parseIso(iso) {
        if (!iso) return null;
        let s = String(iso).trim().replace(" ", "T");
        if (!/[Zz]$|[+-]\d\d:?\d\d$/.test(s)) s += "Z";
        const date = new Date(s);
        return isNaN(date.getTime()) ? null : date;
      }
      function formatCompact(date) {
        const now = /* @__PURE__ */ new Date();
        if (date.getFullYear() !== now.getFullYear()) {
          return date.toLocaleDateString(void 0, {
            day: "numeric",
            month: "short",
            year: "numeric"
          });
        }
        return date.toLocaleDateString(void 0, { day: "numeric", month: "short" }) + " " + date.toLocaleTimeString(void 0, { hour: "2-digit", minute: "2-digit" });
      }
      function formatDateTime(date) {
        return date.toLocaleDateString(void 0, { day: "numeric", month: "short", year: "numeric" }) + " " + date.toLocaleTimeString(void 0, { hour: "2-digit", minute: "2-digit" });
      }
      function formatRelative(date) {
        const now = /* @__PURE__ */ new Date();
        if (now.toDateString() === date.toDateString()) return "Today";
        const yesterday = new Date(now);
        yesterday.setDate(now.getDate() - 1);
        if (yesterday.toDateString() === date.toDateString()) return "Yesterday";
        const seconds = Math.round((now.getTime() - date.getTime()) / 1e3);
        if (seconds > 0 && seconds < 86400 * 7) {
          const days = Math.floor(seconds / 86400);
          return days + (days === 1 ? " day ago" : " days ago");
        }
        const opts = { month: "short", day: "numeric" };
        if (date.getFullYear() !== now.getFullYear()) opts.year = "numeric";
        return date.toLocaleDateString(void 0, opts);
      }
      function format(date, fmt) {
        if (fmt === "relative") return formatRelative(date);
        if (fmt === "date")
          return date.toLocaleDateString(void 0, {
            day: "numeric",
            month: "short",
            year: "numeric"
          });
        if (fmt === "datetime") return formatDateTime(date);
        return formatCompact(date);
      }
      function formatIso(iso, fmt) {
        const date = parseIso(iso);
        return date ? format(date, fmt) : iso || "";
      }
      function hydrate(root) {
        (root ?? document).querySelectorAll("time[data-lt]").forEach(function(el) {
          const raw = el.getAttribute("datetime");
          const date = parseIso(raw);
          if (!date) return;
          el.textContent = format(date, el.getAttribute("data-lt"));
          el.title = date.toLocaleString() + " (UTC: " + raw + ")";
        });
      }
      window.AppLocalTime = { hydrate, formatIso };
      document.addEventListener("DOMContentLoaded", function() {
        hydrate(document);
      });
      document.addEventListener("dashboard-library-results-changed", function() {
        hydrate(document.getElementById("dashboard-podcast-results"));
      });
    }
  });
  require_local_time();
})();
