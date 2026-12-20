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
  function list(value, parse) {
    if (!Array.isArray(value)) throw new Error("Expected a list");
    return value.map(parse);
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
  function required(element, name) {
    if (!element) throw new Error("Missing page element: " + name);
    return element;
  }
  function byId(id, type) {
    const node = required(document.getElementById(id), id);
    if (type && !(node instanceof type)) throw new Error("Unexpected control type: " + id);
    return node;
  }
  function target(event) {
    return event.target instanceof Element ? event.target : null;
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

  // frontend/v2.ts
  var require_v2 = __commonJS({
    "frontend/v2.ts"() {
      init_contracts();
      init_dom();
      function bindNavigation() {
        document.addEventListener("click", (event) => {
          if (target(event)?.closest("[data-add-podcast]") && document.querySelector("#add-podcast-dialog")) {
            event.preventDefault();
            document.querySelector("#add-podcast-dialog")?.showModal();
          }
          const open = target(event)?.closest("[data-open-dialog]");
          if (open?.dataset.openDialog) {
            const dialog = document.getElementById(open.dataset.openDialog);
            if (dialog instanceof HTMLDialogElement) dialog.showModal();
          }
          const close = target(event)?.closest("[data-close-dialog]");
          if (close) close.closest("dialog")?.close();
          if (target(event)?.closest("[data-toggle-sidebar]"))
            setSidebar(!sidebar?.hasAttribute("data-open"));
          if (target(event)?.closest("[data-close-sidebar]")) setSidebar(false);
        });
        document.querySelectorAll("[data-feed-apps]").forEach(
          (button) => button.addEventListener(
            "click",
            run(async () => {
              try {
                const response = await fetch(
                  "/account/feed?view=" + encodeURIComponent(
                    document.getElementById("dashboard-podcast-results")?.dataset.libraryView ?? new URL(location.href).searchParams.get("view") ?? "mine"
                  )
                );
                if (!response.ok) throw new Error("Could not load feed URL");
                const links = await objectResponse(response);
                const url = new URL(string(links.apps), location.href);
                if (url.origin !== location.origin || !url.pathname.startsWith("/subscribe/"))
                  throw new Error("Unexpected subscription link");
                window.location.assign(url.href);
              } catch (error) {
                window.appToast(message(error), { type: "error" });
              }
            })
          )
        );
        const sidebar = document.querySelector(".app-sidebar"), menuButton = document.querySelector("[data-toggle-sidebar]");
        function setSidebar(open) {
          if (!sidebar) return;
          sidebar.toggleAttribute("data-open", open);
          const backdrop = document.querySelector(".sidebar-backdrop");
          if (backdrop) backdrop.hidden = !open;
          menuButton?.setAttribute("aria-expanded", String(open));
          for (const element of document.querySelectorAll(
            ".app-main,.mobile-bottom,.mobile-appbar"
          ))
            element.inert = open;
          if (open) sidebar.querySelector("[data-close-sidebar]")?.focus();
          else menuButton?.focus();
        }
        document.addEventListener("keydown", (event) => {
          if (!sidebar?.hasAttribute("data-open")) return;
          if (event.key === "Escape") {
            event.preventDefault();
            setSidebar(false);
          }
          if (event.key === "Tab") {
            const items = Array.from(sidebar.querySelectorAll("a,button")).filter(
              (el) => !el.hidden && el.getClientRects().length
            );
            const first = items[0], last = items.at(-1);
            if (event.shiftKey && document.activeElement === first) {
              event.preventDefault();
              last?.focus();
            } else if (!event.shiftKey && document.activeElement === last) {
              event.preventDefault();
              first?.focus();
            }
          }
        });
        matchMedia("(max-width:900px)").addEventListener("change", () => {
          if (sidebar?.hasAttribute("data-open")) setSidebar(false);
        });
      }
      function bindForms() {
        const setupProvider = document.querySelector("#setup-provider");
        if (setupProvider) {
          const update = () => {
            byId("setup-custom").hidden = setupProvider.value !== "custom";
          };
          setupProvider.addEventListener("change", update);
          update();
        }
        document.querySelectorAll(".app-sidebar .primary-navigation>a,.mobile-bottom>a").forEach((link) => {
          const url = new URL(link.href), current = new URL(location.href);
          let active = url.pathname === current.pathname;
          if (url.pathname === "/")
            active = active && !url.hash && (url.searchParams.get("view") ?? "mine") === (current.searchParams.get("view") ?? "mine");
          else if (url.pathname === "/admin/ai/transcription")
            active = current.pathname.startsWith("/admin") && current.pathname !== "/admin/queue";
          if (active) link.setAttribute("aria-current", "page");
        });
        if (location.hash === "#add")
          document.querySelector("#add-podcast-dialog")?.showModal();
        document.querySelectorAll("[data-json-form]").forEach(
          (form) => form.addEventListener(
            "submit",
            run(async (event) => {
              event.preventDefault();
              const status = required(form.querySelector("[role=status]"), "status");
              try {
                const response = await fetch(form.action, { method: "POST", body: new FormData(form) });
                const data = await objectResponse(response);
                if (!response.ok || data.status !== "success")
                  throw new Error(string(data.detail ?? "Could not save"));
                status.textContent = string(data.detail ?? "Saved");
              } catch (error) {
                status.textContent = message(error);
              }
            })
          )
        );
        document.querySelectorAll("[data-reset-field]").forEach(
          (button) => button.addEventListener("click", () => {
            if (!button.dataset.resetField) return;
            const field = byId(button.dataset.resetField, HTMLTextAreaElement);
            field.value = field.dataset.default ?? "";
            field.dispatchEvent(new Event("input", { bubbles: true }));
          })
        );
        document.getElementById("preview-timeline-prompt")?.addEventListener(
          "click",
          run(async () => {
            const output = byId("timeline-prompt-preview");
            output.textContent = "Loading…";
            byId("prompt-preview-dialog", HTMLDialogElement).showModal();
            try {
              const response = await fetch("/admin/prompts/timeline/preview", {
                method: "POST",
                body: new FormData(byId("timeline-prompts-form", HTMLFormElement))
              });
              const data = await objectResponse(response);
              if (!response.ok) throw new Error(string(data.detail));
              output.textContent = string(data.system_prompt) + "\n\n" + JSON.stringify(record(data.schema), null, 2);
            } catch (error) {
              output.textContent = message(error);
            }
          })
        );
      }
      var speechProvider = document.querySelector("#speech-provider");
      function options(id, values) {
        const list2 = byId(id), field = byId(id === "speech-models" ? "speech-model" : "speech-voice", HTMLInputElement), picker = byId(field.id + "-picker", HTMLSelectElement);
        list2.replaceChildren();
        picker.replaceChildren();
        const empty = document.createElement("option");
        empty.value = "";
        empty.textContent = "Choose " + (id === "speech-models" ? "model" : "voice");
        picker.append(empty);
        values.forEach((value) => {
          const option = document.createElement("option");
          option.value = value;
          option.textContent = value;
          list2.append(option.cloneNode(true));
          picker.append(option);
        });
        const manual = document.createElement("option");
        manual.value = "__manual__";
        manual.textContent = "Enter another ID…";
        picker.append(manual);
        picker.value = field.value;
        if (field.value && !values.includes(field.value)) picker.value = "__manual__";
        field.hidden = picker.value !== "__manual__";
      }
      function bindProviders() {
        const provider = document.querySelector("[data-provider-select]");
        document.getElementById("setup-gpu")?.addEventListener(
          "click",
          run(async () => {
            try {
              const response = await fetch("/admin/ai/cuda/setup", { method: "POST" });
              byId("cuda-message").textContent = response.ok ? "GPU setup started; status will update below." : "GPU setup failed. Check logs.";
            } catch {
              byId("cuda-message").textContent = "Could not reach the server.";
            }
          })
        );
        function showProvider() {
          if (!provider) return;
          document.querySelectorAll("[data-provider-panel]").forEach((panel) => {
            panel.hidden = panel.dataset.providerPanel !== provider.value;
            panel.querySelectorAll("input,select").forEach((input) => input.disabled = Boolean(panel.hidden));
          });
        }
        if (provider) {
          provider.addEventListener("change", showProvider);
          showProvider();
        }
        document.querySelectorAll("[data-refresh-models],[data-test-provider]").forEach(
          (button) => button.addEventListener(
            "click",
            run(async () => {
              const name = button.dataset.refreshModels ?? button.dataset.testProvider, panel = button.closest("[data-provider-panel]"), status = panel?.querySelector("[data-provider-status]");
              if (!panel || !status || !name) return;
              const payload = new FormData();
              payload.set("provider", name);
              payload.set("model", panel.querySelector("input[list]")?.value ?? "");
              payload.set(
                "api_key",
                panel.querySelector("input[type=password]")?.value ?? ""
              );
              payload.set(
                "base_url",
                panel.querySelector("[name=custom_llm_base_url]")?.value ?? ""
              );
              button.disabled = true;
              status.textContent = "Connecting…";
              try {
                const response = await fetch(
                  button.dataset.refreshModels ? "/admin/ai/refresh" : "/admin/ai/test",
                  { method: "POST", body: payload }
                );
                const data = await objectResponse(response);
                if (!response.ok || data.error)
                  throw Error(string(data.error ?? data.detail ?? "Connection failed"));
                if (button.dataset.refreshModels) {
                  const models = list(data.models, string);
                  const list2 = byId("models-" + name);
                  list2.replaceChildren();
                  models.forEach((model) => {
                    const option = document.createElement("option");
                    option.value = model;
                    list2.append(option);
                  });
                  status.textContent = `${models.length} models loaded. Choose one above.`;
                } else {
                  if (data.status !== "ok") throw Error("Unexpected connection result");
                  status.textContent = "Connected";
                }
              } catch (error) {
                status.textContent = message(error);
              } finally {
                button.disabled = false;
              }
            })
          )
        );
      }
      function bindSpeechPreview() {
        document.querySelector("#preview-speech")?.addEventListener(
          "click",
          run(async () => {
            const status = byId("speech-status"), button = byId("preview-speech", HTMLButtonElement);
            button.disabled = true;
            status.textContent = "Generating preview…";
            try {
              const response = await fetch("/admin/ai/voice/preview", {
                method: "POST",
                body: new FormData(byId("aiForm", HTMLFormElement))
              });
              if (!response.ok) throw new Error(string((await objectResponse(response)).detail));
              if (!["audio/mpeg", "audio/wav"].includes(response.headers.get("content-type") ?? ""))
                throw new Error("Expected an audio preview");
              const audio = byId("speech-preview", HTMLAudioElement);
              if (audio.src) URL.revokeObjectURL(audio.src);
              audio.src = URL.createObjectURL(await response.blob());
              audio.hidden = false;
              status.textContent = "Preview ready";
            } catch (error) {
              status.textContent = message(error);
            } finally {
              previewEnabled();
            }
          })
        );
        const previewButton = document.querySelector("#preview-speech");
        function previewEnabled() {
          if (!previewButton || !speechProvider) return;
          const provider = speechProvider.value;
          const fieldsReady = ["speech-model", "speech-voice"].every(
            (id) => byId(id, HTMLInputElement).value.trim()
          );
          const keyReady = provider === "custom" || speechProvider.selectedOptions[0]?.dataset.credential === "true" || byId("speech_credential", HTMLInputElement).value.trim();
          previewButton.disabled = provider === "unconfigured" || !fieldsReady || !keyReady || provider === "custom" && !required(
            document.querySelector("[name=tts_base_url]"),
            "tts_base_url"
          ).value.trim();
        }
        document.querySelector("#aiForm")?.addEventListener("input", previewEnabled);
        document.querySelector("#aiForm")?.addEventListener("change", previewEnabled);
        previewEnabled();
      }
      function bindSpeechCatalog() {
        if (!speechProvider) return;
        const speechOptions = {};
        for (const id of ["speech-models", "speech-voices"])
          speechOptions[id] = Array.from(
            document.querySelectorAll(`#${id} option`)
          ).map((o) => ({
            provider: o.dataset.provider,
            value: o.value
          }));
        let catalogRequest = 0;
        function voiceFields() {
          if (!speechProvider) return;
          const provider = speechProvider.value, model = byId("speech-model", HTMLInputElement).value;
          let source = provider;
          if (provider === "openrouter") {
            source = "";
            if (model.startsWith("openai/")) source = "openai";
            if (model.startsWith("google/gemini-")) source = "gemini";
          }
          let voices = (speechOptions["speech-voices"] ?? []).filter((o) => o.provider === source).map((o) => o.value);
          if (source === "openai" && model.replace("openai/", "").startsWith("tts-1"))
            voices = voices.filter((v) => !["ballad", "verse", "marin", "cedar"].includes(v));
          options("speech-voices", voices);
        }
        const speechFields = (event) => {
          catalogRequest++;
          byId("speech-custom").hidden = speechProvider.value !== "custom";
          const models = (speechOptions["speech-models"] ?? []).filter((o) => o.provider === speechProvider.value).map((o) => o.value);
          if (event) {
            byId("speech-model", HTMLInputElement).value = models[0] ?? "";
            byId("speech-voice", HTMLInputElement).value = "";
          }
          options("speech-models", models);
          voiceFields();
          byId("speech-catalog-status").textContent = "Refresh to discover available models and voices. You can also enter an ID.";
        };
        speechProvider.addEventListener("change", speechFields);
        speechFields();
        byId("speech-model", HTMLInputElement).addEventListener("input", () => {
          catalogRequest++;
          voiceFields();
        });
        for (const id of ["speech-model", "speech-voice"])
          document.getElementById(id + "-picker")?.addEventListener("change", (event) => {
            if (!(event.target instanceof HTMLSelectElement)) return;
            const field = byId(id, HTMLInputElement);
            field.hidden = event.target.value !== "__manual__";
            if (event.target.value === "__manual__") {
              field.focus();
              field.select();
            } else {
              field.value = event.target.value;
              field.dispatchEvent(new Event("input", { bubbles: true }));
            }
          });
        document.querySelectorAll("[data-refresh-speech]").forEach(
          (refresh) => refresh.addEventListener(
            "click",
            run(async () => {
              const button = refresh, status = byId("speech-catalog-status"), request = ++catalogRequest;
              const data = new FormData();
              data.set("provider", speechProvider.value);
              data.set("model", byId("speech-model", HTMLInputElement).value);
              data.set("api_key", byId("speech_credential", HTMLInputElement).value);
              data.set(
                "base_url",
                required(document.querySelector("[name=tts_base_url]"), "tts_base_url").value
              );
              button.disabled = true;
              status.textContent = "Refreshing catalog…";
              try {
                const response = await fetch("/admin/ai/voice/catalog", { method: "POST", body: data });
                const raw = await objectResponse(response);
                if (request !== catalogRequest) return;
                if (!response.ok) throw Error(string(raw.detail ?? "Could not refresh catalog."));
                const catalog = {
                  models: list(raw.models, string),
                  voices: list(raw.voices, string),
                  note: string(raw.note ?? "")
                };
                if (button.dataset.refreshSpeech === "models") options("speech-models", catalog.models);
                else options("speech-voices", catalog.voices);
                if (speechProvider.value === "gemini")
                  speechOptions["speech-voices"] = (speechOptions["speech-voices"] ?? []).filter((o) => o.provider !== "gemini").concat(catalog.voices.map((value) => ({ provider: "gemini", value })));
                status.textContent = `${catalog.models.length} models · ${catalog.voices.length} voices. ${catalog.note}`;
              } catch (error) {
                if (request === catalogRequest) status.textContent = message(error);
              } finally {
                button.disabled = false;
              }
            })
          )
        );
      }
      function bindLibrary() {
        document.addEventListener("library-membership-changed", (event) => {
          if (!(event instanceof CustomEvent)) return;
          const detail = record(event.detail);
          if (document.getElementById("dashboard-podcast-results")?.dataset.libraryView === "mine" && !flag(detail.in_user_library))
            document.querySelector(`.mobile-podcast[data-subscription-id="${count(detail.subscription_id)}"]`)?.remove();
        });
        if (location.hash === "#processing-settings")
          document.getElementById("settings-form")?.classList.remove("hidden");
      }
      function bindTools() {
        document.querySelectorAll("[data-autosize]").forEach((field) => {
          const resize = () => {
            field.style.height = "0px";
            const style = getComputedStyle(field);
            field.style.height = field.scrollHeight + parseFloat(style.borderTopWidth) + parseFloat(style.borderBottomWidth) + "px";
          };
          field.addEventListener("input", resize);
          window.addEventListener("resize", resize);
          if ("fonts" in document)
            document.fonts.ready.then(resize).catch(() => console.error("v2: document.fonts.ready.then failed"));
          resize();
        });
        document.getElementById("copy-prompt")?.addEventListener(
          "click",
          run(async () => {
            const status = byId("copy-prompt-status");
            try {
              await navigator.clipboard.writeText(byId("timeline-prompt-preview").textContent);
              status.textContent = "Copied";
            } catch {
              status.textContent = "Could not copy. Select and copy the text manually.";
            }
          })
        );
        document.querySelectorAll("[data-remove-key]").forEach(
          (button) => button.addEventListener(
            "click",
            run(async () => {
              const status = button.closest("[data-provider-panel]")?.querySelector("[data-provider-status]");
              if (!status) return;
              button.disabled = true;
              try {
                const response = await fetch("/admin/ai/credentials/" + button.dataset.removeKey, {
                  method: "DELETE"
                });
                const data = await objectResponse(response);
                if (!response.ok) throw Error(string(data.detail));
                status.textContent = string(data.message);
                const keyInput = button.closest("[data-provider-panel]")?.querySelector("input[type=password]");
                if (keyInput) {
                  keyInput.setAttribute("placeholder", "No saved key");
                  const label = keyInput.closest("label")?.querySelector("span");
                  if (label) label.textContent = "API key";
                }
                window.appToast(string(data.message), { type: "success" });
              } catch (error) {
                status.textContent = message(error);
              } finally {
                button.disabled = false;
              }
            })
          )
        );
      }
      function previousModels(value) {
        let previous = value;
        if (typeof value === "string") {
          try {
            previous = JSON.parse(value);
          } catch {
            return [value];
          }
        }
        return Array.isArray(previous) ? list(previous, string) : [string(previous ?? "")];
      }
      function bindUpgradeHistory() {
        const history = document.getElementById("upgrade-history-data");
        if (history) {
          try {
            let section2 = function(title) {
              const node = document.createElement("section"), heading = document.createElement("h3");
              heading.textContent = title;
              node.className = "settings-section";
              node.append(heading);
              container.append(node);
              return node;
            }, paragraph2 = function(parent, text) {
              const p = document.createElement("p");
              p.textContent = text;
              parent.append(p);
            };
            var section = section2, paragraph = paragraph2;
            const raw = JSON.parse(history.textContent), data = record(typeof raw === "string" ? JSON.parse(raw) : raw), container = byId("upgrade-history-content");
            const names = {
              ai_model_cascade: "Gemini text",
              openai_model: "OpenAI text",
              anthropic_model: "Anthropic text",
              openrouter_model: "OpenRouter text",
              custom_llm_model: "Custom text",
              gemini_tts_model_cascade: "Gemini speech"
            };
            const actions = section2("Actions recorded at upgrade");
            paragraph2(
              actions,
              flag(data.speech_setup_required ?? false) ? string(data.speech_action) : "No speech configuration action was recorded."
            );
            paragraph2(
              actions,
              "This records the upgrade, so an action shown here may already have been completed."
            );
            const models = section2("Model selections");
            const historyModels = list(data.models ?? [], record);
            if (!historyModels.length) paragraph2(models, "No model selections changed.");
            for (const model of historyModels) {
              const item = document.createElement("div");
              item.className = "migration-model";
              const heading = document.createElement("h4");
              heading.textContent = names[string(model.setting)] ?? string(model.setting);
              item.append(heading);
              paragraph2(item, "Retained: " + (string(model.selected ?? "") || "Not configured"));
              const details = document.createElement("details"), summary = document.createElement("summary"), list2 = document.createElement("ul");
              summary.textContent = "Previously configured models";
              details.append(summary, list2);
              for (const value of previousModels(model.previous)) {
                const li = document.createElement("li");
                li.textContent = value.trim() || "Not configured";
                list2.append(li);
              }
              item.append(details);
              models.append(item);
            }
            for (const [key, title] of [
              ["credential_policy", "Credentials"],
              ["cut_tones", "Cut tones"],
              ["ownership", "Ownership"],
              ["converted_jobs", "Queued jobs converted"]
            ])
              if (data[key] !== void 0)
                paragraph2(
                  section2(title),
                  key === "converted_jobs" ? String(count(data[key])) : string(data[key])
                );
            const retired = list(data.retired ?? [], string);
            if (retired.length) {
              const node = section2("Retired features"), list2 = document.createElement("ul");
              for (const value of retired) {
                const li = document.createElement("li");
                li.textContent = value;
                list2.append(li);
              }
              node.append(list2);
            }
          } catch {
            byId("upgrade-history-content").textContent = "The saved upgrade history cannot be displayed.";
          }
        }
      }
      bindNavigation();
      bindForms();
      bindSpeechCatalog();
      bindProviders();
      bindSpeechPreview();
      bindLibrary();
      bindTools();
      bindUpgradeHistory();
    }
  });
  require_v2();
})();
