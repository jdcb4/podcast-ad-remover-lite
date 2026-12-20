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

  // frontend/lib/contracts.ts
  function isRecord(value) {
    return typeof value === "object" && value !== null && !Array.isArray(value);
  }
  function record(value) {
    if (!isRecord(value)) throw new Error("Expected an object");
    return value;
  }
  function string(value) {
    if (typeof value !== "string") throw new Error("Expected text");
    return value;
  }
  function flag(value) {
    if (typeof value !== "boolean") throw new Error("Expected true or false");
    return value;
  }
  function count(value) {
    if (typeof value !== "number" || !Number.isSafeInteger(value) || value < 0)
      throw new Error("Expected a non-negative integer");
    return value;
  }
  async function objectResponse(response) {
    const type = response.headers.get("content-type");
    if (type && !/^application\/(?:[\w.+-]+\+)?json\b/i.test(type)) throw new Error("Expected JSON");
    return record(await response.json());
  }
  var init_contracts = __esm({
    "frontend/lib/contracts.ts"() {
      "use strict";
    }
  });

  // frontend/lib/dom.ts
  function target(event) {
    return event.target instanceof Element ? event.target : null;
  }
  var init_dom = __esm({
    "frontend/lib/dom.ts"() {
      "use strict";
    }
  });

  // frontend/dashboard-library.ts
  var require_dashboard_library = __commonJS({
    "frontend/dashboard-library.ts"() {
      init_contracts();
      init_dom();
      function setButtonState(form, inLibrary) {
        const button = form.querySelector('button[type="submit"]');
        const action = form.querySelector('input[name="action"]');
        const icon = button?.querySelector("svg");
        if (!button || !action) return;
        action.value = inLibrary ? "remove" : "add";
        button.title = inLibrary ? "Remove from My Podcasts" : "Add to My Podcasts";
        button.setAttribute("aria-label", button.title);
        button.classList.toggle("text-link", inLibrary);
        button.classList.toggle("text-text-muted", !inLibrary);
        if (icon) icon.setAttribute("fill", inLibrary ? "currentColor" : "none");
      }
      function updateCounts(card, result) {
        const membershipCount = card?.querySelector(".library-user-count");
        if (membershipCount) {
          const count2 = Number(result.user_library_count || 0);
          membershipCount.dataset.count = String(count2);
          membershipCount.textContent = `${count2} user${count2 === 1 ? "" : "s"}`;
        }
        const myCount = document.getElementById("my-podcast-count");
        if (myCount && result.changed) {
          const current = Number(myCount.textContent || 0);
          myCount.textContent = String(Math.max(0, current + (result.in_user_library ? 1 : -1)));
        }
      }
      async function submitMembership(form) {
        const button = form.querySelector('button[type="submit"]');
        const card = form.closest(".podcast-card");
        if (button) button.disabled = true;
        try {
          const response = await fetch(form.action, {
            method: "POST",
            body: new FormData(form),
            headers: {
              Accept: "application/json",
              "X-Requested-With": "fetch"
            },
            credentials: "same-origin"
          });
          if (!response.ok) throw new Error(`Request failed (${response.status})`);
          const raw = await objectResponse(response);
          const result = {
            changed: flag(raw.changed),
            in_user_library: flag(raw.in_user_library),
            user_library_count: count(raw.user_library_count),
            subscription_id: count(raw.subscription_id),
            message: string(raw.message)
          };
          setButtonState(form, result.in_user_library);
          updateCounts(card, result);
          const grid = document.getElementById("podcast-grid");
          if (grid?.dataset.libraryView === "mine" && !result.in_user_library && card) {
            card.remove();
            document.querySelector(`.podcast-table-row[data-subscription-id="${result.subscription_id}"]`)?.remove();
          }
          document.dispatchEvent(new CustomEvent("library-membership-changed", { detail: result }));
          window.appToast(result.message, { type: "success" });
        } catch {
          window.appToast("Could not update My Podcasts. Please try again.", { type: "error" });
        } finally {
          if (button?.isConnected) button.disabled = false;
        }
      }
      document.addEventListener("submit", (event) => {
        const form = target(event)?.closest(".library-membership-form");
        if (!form) return;
        event.preventDefault();
        submitMembership(form).catch(() => console.error("dashboard-library: submitMembership failed"));
      });
    }
  });
  require_dashboard_library();
})();
