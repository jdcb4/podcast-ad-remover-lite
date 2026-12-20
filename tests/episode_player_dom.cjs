const fs = require('node:fs');
const assert = require('node:assert/strict');
const { JSDOM } = require('jsdom');
const { element, htmlElement } = require('./dom_helpers.cjs');
(async () => {
  const html = fs.readFileSync(0, 'utf8');
  const dom = new JSDOM(html, {
    url: 'http://localhost/subscriptions/90',
    runScripts: 'outside-only',
  });
  const w = dom.window;
  /** @type {FakeAudio[]} */
  const players = [];
  class FakeAudio extends w.EventTarget {
    src = '';
    ended = false;
    fail = false;

    constructor() {
      super();
      players.push(this);
      this.paused = true;
      this.currentTime = 0;
      this.duration = NaN;
    }
    play() {
      if (this.fail) return Promise.reject(new Error('unavailable'));
      this.paused = false;
      this.dispatchEvent(new w.Event('play'));
      return Promise.resolve();
    }
    pause() {
      this.paused = true;
      this.dispatchEvent(new w.Event('pause'));
    }
  }
  Object.defineProperty(w, 'Audio', { value: FakeAudio });
  w.eval(fs.readFileSync('app/web/static/js/episode-player.js', 'utf8'));
  const button = htmlElement(w.document, '[data-episode-play]');
  assert.ok(button.parentElement);
  const controls = htmlElement(button.parentElement, '[data-episode-progress]');
  const seek = htmlElement(controls, 'input');
  assert.ok(seek instanceof w.HTMLInputElement);
  const tick = () => new Promise((resolve) => setImmediate(resolve));
  button.click();
  await tick();
  const [audio] = players;
  assert.ok(audio);
  assert.equal(audio.src, '/episodes/90/audio');
  assert.equal(button.getAttribute('aria-label'), 'Pause episode');
  assert.equal(element(button, '[data-play-icon]').hasAttribute('hidden'), true);
  assert.equal(element(button, '[data-pause-icon]').hasAttribute('hidden'), false);
  assert.equal(controls.hidden, false);
  assert.equal(seek.disabled, true);
  audio.duration = 120;
  audio.currentTime = 30;
  audio.dispatchEvent(new w.Event('loadedmetadata'));
  assert.equal(seek.value, '25');
  assert.equal(htmlElement(controls, '[data-episode-time]').textContent, '0:30 / 2:00');
  seek.value = '50';
  seek.dispatchEvent(new w.Event('input', { bubbles: true }));
  assert.equal(audio.currentTime, 60);
  button.click();
  await tick();
  assert.equal(audio.paused, true);
  assert.equal(button.getAttribute('aria-label'), 'Play episode');
  assert.equal(element(button, '[data-play-icon]').hasAttribute('hidden'), false);
  assert.equal(element(button, '[data-pause-icon]').hasAttribute('hidden'), true);
  button.click();
  await tick();
  assert.equal(audio.currentTime, 60);
  const card = button.closest('.episode-card');
  assert.ok(card);
  const second = card.cloneNode(true);
  assert.ok(second instanceof w.HTMLElement);
  const secondButton = htmlElement(second, '[data-episode-play]');
  secondButton.dataset.episodePlay = '91';
  secondButton.dataset.audioUrl = '/episodes/91/audio';
  htmlElement(w.document, '#episodes-grid').append(second);
  secondButton.click();
  await tick();
  assert.equal(audio.src, '/episodes/91/audio');
  assert.equal(button.getAttribute('aria-label'), 'Play episode');
  assert.equal(controls.hidden, true);
  audio.ended = true;
  audio.paused = true;
  audio.dispatchEvent(new w.Event('ended'));
  assert.equal(secondButton.getAttribute('aria-label'), 'Play episode');
  audio.fail = true;
  secondButton.click();
  await tick();
  assert(htmlElement(second, '[data-episode-error]').textContent.includes('Unable to play'));
  // Search results can replace cards without losing the active control state.
  const replacement = second.cloneNode(true);
  assert.ok(replacement instanceof w.HTMLElement);
  second.replaceWith(replacement);
  await tick();
  assert.equal(htmlElement(replacement, '[data-episode-progress]').hidden, false);
  dom.window.close();
})().catch((error) => {
  console.error(error);
  process.exit(1);
});
