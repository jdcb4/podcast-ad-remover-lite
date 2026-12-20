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
  function count(value) {
    if (typeof value !== "number" || !Number.isSafeInteger(value) || value < 0)
      throw new Error("Expected a non-negative integer");
    return value;
  }
  function list(value, parse) {
    if (!Array.isArray(value)) throw new Error("Expected a list");
    return value.map(parse);
  }
  var init_contracts = __esm({
    "frontend/lib/contracts.ts"() {
      "use strict";
    }
  });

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
  function message(error) {
    return error instanceof Error ? error.message : "Unexpected error";
  }
  function run(action) {
    return (event) => {
      action(event).catch((error) => {
        console.error("Browser action failed", error instanceof Error ? error.name : "unknown");
        window.appToast("The action could not be completed. Please try again.", { type: "error" });
      });
    };
  }
  var init_dom = __esm({
    "frontend/lib/dom.ts"() {
      "use strict";
    }
  });

  // frontend/podcast-operations.ts
  var require_podcast_operations = __commonJS({
    "frontend/podcast-operations.ts"() {
      init_contracts();
      init_dom();
      function counts(value) {
        return Object.fromEntries(Object.entries(record(value)).map(([k, v]) => [k, count(v)]));
      }
      function batch(value) {
        const row = record(value);
        return { id: count(row.id), status: string(row.status), counts: counts(row.counts) };
      }
      function parsePreview(value) {
        const row = record(value);
        const items = list(row.items, (raw) => {
          const item = record(raw);
          const data = record(item.entry);
          return {
            entry: {
              guid: string(data.guid),
              title: string(data.title),
              pub_date: string(data.pub_date ?? "")
            },
            episode_id: item.episode_id === null ? null : count(item.episode_id),
            candidates: list(item.candidates, count)
          };
        });
        if (!["feed", "archive"].includes(string(row.kind)) || items.length !== count(row.total))
          throw new Error("Invalid preview");
        const existing_episodes = list(row.existing_episodes, (raw) => {
          const ep = record(raw);
          return { id: count(ep.id), title: string(ep.title), pub_date: string(ep.pub_date ?? "") };
        });
        return {
          items,
          existing_episodes,
          total: items.length,
          kind: string(row.kind),
          preview_id: string(row.preview_id),
          counts: counts(row.counts)
        };
      }
      function init() {
        const root = document.getElementById("podcast-operations");
        if (!root) return;
        const base = "/subscriptions/" + root.dataset.subscriptionId, status = byId("podcast-operation-status"), dialog = byId("podcast-operation-dialog", HTMLDialogElement);
        let preview = null;
        const request = (path, payload) => requestOperation(base, path, payload);
        bindBatches(status, request);
        root.querySelectorAll("[data-preview-operation]").forEach(
          (button) => button.addEventListener(
            "click",
            run(async () => {
              button.disabled = true;
              status.textContent = "Discovering available history…";
              try {
                preview = parsePreview(
                  await request("/operations/preview", {
                    kind: button.dataset.previewOperation,
                    url: button.dataset.previewOperation === "feed" ? byId("replacement-feed", HTMLInputElement).value : null
                  })
                );
                if (preview.kind !== button.dataset.previewOperation) throw Error("Unexpected preview");
                renderPreview(preview, dialog);
                status.textContent = "Review ready";
                dialog.showModal();
              } catch (error) {
                status.textContent = message(error);
              } finally {
                button.disabled = false;
              }
            })
          )
        );
        byId("confirm-podcast-operation").addEventListener(
          "click",
          run(async (event) => {
            const button = event.currentTarget, output = byId("podcast-confirm-status");
            if (!(button instanceof HTMLButtonElement) || !preview) return;
            const current = preview;
            button.disabled = true;
            try {
              const choices = /* @__PURE__ */ new Map();
              for (const field of dialog.querySelectorAll("select[data-guid]")) {
                if (!field.value || !field.dataset.guid) throw Error("Review every unmatched episode.");
                const value = field.value === "other" ? Number(
                  field.nextElementSibling instanceof HTMLInputElement ? field.nextElementSibling.value : NaN
                ) : Number(field.value);
                if (field.value !== "new" && (!Number.isSafeInteger(value) || !current.existing_episodes.some((x) => x.id === value)))
                  throw Error("Choose a valid existing episode from the list.");
                choices.set(field.dataset.guid, field.value === "new" ? null : value);
              }
              if (record(
                await request("/operations/confirm", {
                  preview_id: current.preview_id,
                  choices: Object.fromEntries(choices)
                })
              ).status !== "ok")
                throw Error("Unexpected result");
              dialog.close();
              status.textContent = "Podcast action confirmed.";
              if (preview.kind === "archive") {
                const keep = document.querySelector("[name=keep_whole_show]");
                if (keep) keep.checked = true;
                const inherited = document.querySelector("[name=inherit_retention]");
                if (inherited) {
                  inherited.checked = false;
                  inherited.dispatchEvent(new Event("change", { bubbles: true }));
                }
              }
              window.location.reload();
            } catch (error) {
              output.textContent = message(error);
            } finally {
              button.disabled = false;
            }
          })
        );
      }
      init();
      function renderPreview(preview, dialog) {
        byId("podcast-operation-title").textContent = preview.kind === "archive" ? "Process whole show" : "Change source feed";
        byId("podcast-operation-summary").textContent = `${preview.total} available episodes: ` + Object.entries(preview.counts).map(([k, v]) => `${v} ${k}`).join(", ");
        byId("podcast-operation-warning").textContent = preview.kind === "archive" ? "Confirmation keeps the whole show and disables automatic retention for this podcast. Processing may take a long time, use substantial storage and incur provider charges. Only available RSS history is included. The page reloads after confirmation; save any other podcast-setting edits first." : "Review unmatched entries. Existing publications and subscription links will be preserved. New entries will follow normal download settings. The page reloads after confirmation; save any other podcast-setting edits first.";
        const list2 = byId("podcast-operation-items");
        list2.replaceChildren();
        if (preview.kind === "feed") {
          for (const item of preview.items.filter((x) => x.episode_id === null)) {
            const label = document.createElement("label"), name = document.createElement("span"), select = document.createElement("select");
            label.className = "setting-row";
            select.className = "select";
            select.dataset.guid = item.entry.guid;
            name.textContent = item.entry.title + " (" + (item.entry.pub_date || "unknown date") + ")";
            select.add(new Option("Choose how to handle this episode", ""));
            select.add(new Option("Treat as a new episode", "new"));
            for (const id of item.candidates) {
              const candidate = preview.existing_episodes.find((x) => x.id === id);
              if (!candidate) throw Error("Invalid episode match");
              select.add(
                new Option(
                  "Possible match: " + candidate.title + " (" + (candidate.pub_date || "unknown date") + ")",
                  String(candidate.id)
                )
              );
            }
            select.add(new Option("Choose another existing episode…", "other"));
            const existing = document.createElement("input");
            existing.className = "input";
            existing.hidden = true;
            existing.setAttribute("list", "existing-episode-choices");
            existing.setAttribute("aria-label", "Existing episode ID or title");
            select.addEventListener("change", () => {
              existing.hidden = select.value !== "other";
            });
            label.append(name, select, existing);
            list2.append(label);
          }
        }
        let catalog = document.getElementById("existing-episode-choices");
        if (!catalog) {
          catalog = document.createElement("datalist");
          catalog.id = "existing-episode-choices";
          dialog.append(catalog);
        }
        catalog.replaceChildren();
        for (const candidate of preview.existing_episodes) {
          catalog.append(
            new Option(
              candidate.title + " (" + (candidate.pub_date || "unknown date") + ")",
              String(candidate.id)
            )
          );
        }
        byId("podcast-confirm-status").textContent = "";
      }
      function bindBatches(status, request) {
        const batches = async () => {
          try {
            const data = list(await request("/archive-batches"), batch), list2 = byId("archive-batches");
            list2.replaceChildren();
            for (const batch2 of data) {
              const section = document.createElement("section"), p = document.createElement("p");
              p.textContent = `Archive batch ${batch2.id}: ${batch2.status} — ` + Object.entries(batch2.counts).map(([key, value]) => `${value} ${key}`).join(", ");
              section.append(p);
              if (["active", "paused"].includes(batch2.status)) {
                for (const action of [batch2.status === "paused" ? "resume" : "pause", "cancel"]) {
                  const button = document.createElement("button");
                  button.type = "button";
                  button.className = "btn-secondary";
                  button.textContent = action.charAt(0).toUpperCase() + action.slice(1);
                  button.addEventListener(
                    "click",
                    run(async () => {
                      button.disabled = true;
                      try {
                        if (record(await request("/archive-batches/" + batch2.id, { action })).status !== "ok")
                          throw Error("Unknown response");
                        status.textContent = "Batch updated. Active episodes finish; retention stays unchanged.";
                        await batches();
                      } catch (error) {
                        status.textContent = message(error);
                      } finally {
                        button.disabled = false;
                      }
                    })
                  );
                  section.append(button);
                }
              }
              list2.append(section);
            }
          } catch (error) {
            status.textContent = message(error);
          }
        };
        batches().catch(() => console.error("podcast-operations: batches failed"));
        setInterval(() => {
          if (!document.hidden)
            batches().catch(() => console.error("podcast-operations: batches failed"));
        }, 15e3);
      }
      async function requestOperation(base, path, payload) {
        const headers = { Accept: "application/json" };
        const options = { headers };
        if (payload) {
          options.method = "POST";
          headers["Content-Type"] = "application/json";
          options.body = JSON.stringify(payload);
        }
        const response = await fetch(base + path, options);
        if (response.redirected) throw Error("Session expired. Reload the page and sign in again.");
        let data;
        try {
          data = await response.json();
        } catch {
          throw Error(
            `Unexpected server response (HTTP ${response.status}). Reload the page and try again.`
          );
        }
        if (!response.ok) {
          const err = record(data);
          const message2 = [err.detail, err.message, err.error].find(
            (value) => typeof value === "string" && value
          );
          throw Error(typeof message2 === "string" ? message2 : "Could not complete the action.");
        }
        return data;
      }
    }
  });
  require_podcast_operations();
})();
