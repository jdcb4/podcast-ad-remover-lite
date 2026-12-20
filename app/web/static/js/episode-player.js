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
  function target(event) {
    return event.target instanceof Element ? event.target : null;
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

  // frontend/episode-player.ts
  var require_episode_player = __commonJS({
    "frontend/episode-player.ts"() {
      init_dom();
      function init() {
        const grid = document.getElementById("episodes-grid");
        if (!grid) return;
        const audio = new Audio();
        audio.preload = "none";
        let activeId = null;
        let generation = 0;
        let error = "";
        const clock = (seconds) => {
          const value = Math.floor(Number.isFinite(seconds) ? seconds : 0);
          const hours = Math.floor(value / 3600);
          const minutes = Math.floor(value / 60) % 60;
          return (hours ? `${hours}:${String(minutes).padStart(2, "0")}` : minutes) + `:${String(value % 60).padStart(2, "0")}`;
        };
        const render = () => {
          grid.querySelectorAll("[data-episode-play]").forEach((button) => {
            const active = button.dataset.episodePlay === activeId;
            const playing = active && !audio.paused && !audio.ended;
            button.setAttribute("aria-label", playing ? "Pause episode" : "Play episode");
            button.setAttribute("aria-pressed", String(playing));
            button.title = playing ? "Pause" : "Play";
            button.querySelector("[data-play-icon]")?.toggleAttribute("hidden", playing);
            button.querySelector("[data-pause-icon]")?.toggleAttribute("hidden", !playing);
            const controls = button.parentElement?.querySelector("[data-episode-progress]");
            if (!controls) return;
            controls.hidden = !active;
            if (!active) return;
            const seek = controls.querySelector("input");
            if (!seek) return;
            const duration = Number.isFinite(audio.duration) ? audio.duration : 0;
            seek.disabled = !duration;
            seek.value = String(duration ? audio.currentTime / duration * 100 : 0);
            const text = `${clock(audio.currentTime)} / ${clock(duration)}`;
            seek.setAttribute("aria-valuetext", text);
            const time = controls.querySelector("[data-episode-time]");
            if (time && time.textContent !== text) time.textContent = text;
            const status = controls.querySelector("[data-episode-error]");
            if (status && status.textContent !== error) status.textContent = error;
          });
        };
        grid.addEventListener(
          "click",
          run(async (event) => {
            const button = target(event)?.closest("[data-episode-play]");
            if (!button?.dataset.episodePlay || !button.dataset.audioUrl) return;
            if (activeId === button.dataset.episodePlay && !audio.paused) {
              generation++;
              audio.pause();
              render();
              return;
            }
            const attempt = ++generation;
            if (activeId !== button.dataset.episodePlay) {
              audio.pause();
              activeId = button.dataset.episodePlay;
              audio.src = button.dataset.audioUrl;
            }
            error = "";
            if (audio.ended) audio.currentTime = 0;
            render();
            try {
              await audio.play();
            } catch {
              if (attempt !== generation) return;
              error = "Unable to play audio. Try again or download it.";
            }
            render();
          }),
          true
        );
        grid.addEventListener("input", (event) => {
          if (!(event.target instanceof HTMLInputElement) || event.target.dataset.episodeSeek !== activeId)
            return;
          if (Number.isFinite(audio.duration) && audio.duration > 0) {
            audio.currentTime = Number(event.target.value) / 100 * audio.duration;
            render();
          }
        });
        ["play", "pause", "ended", "timeupdate", "loadedmetadata", "durationchange"].forEach((name) => {
          audio.addEventListener(name, render);
        });
        audio.addEventListener("error", () => {
          error = "Unable to play audio. Try again or download it.";
          render();
        });
        new MutationObserver(render).observe(grid, { childList: true, subtree: true });
        window.addEventListener("pagehide", () => audio.pause());
      }
      init();
    }
  });
  require_episode_player();
})();
