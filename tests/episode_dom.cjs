// Execute the shipped script against actual server-rendered HTML. No browser/network.
const { JSDOM } = require('jsdom');
const fs = require('node:fs');
const assert = require('node:assert/strict');

const { htmlElement } = require('./dom_helpers.cjs');

/**
 * @param {unknown} value
 * @returns {value is {
 *   deleteEpisode(id: number): Promise<void>,
 *   performServerSearch(term: string): Promise<void>,
 *   toggleDescription(id: number): void,
 *   toggleProcessingSettings(button: HTMLElement): void,
 * }}
 */
function hasEpisodeControls(value) {
  return (
    typeof value === 'object' &&
    value !== null &&
    'deleteEpisode' in value &&
    typeof value.deleteEpisode === 'function' &&
    'performServerSearch' in value &&
    typeof value.performServerSearch === 'function' &&
    'toggleDescription' in value &&
    typeof value.toggleDescription === 'function' &&
    'toggleProcessingSettings' in value &&
    typeof value.toggleProcessingSettings === 'function'
  );
}

async function run() {
  const dom = new JSDOM(fs.readFileSync(0, 'utf8'), {
    url: 'http://localhost/subscriptions/90',
    runScripts: 'outside-only',
  });
  const w = dom.window;
  /** @type {string[]} */
  const messages = [];
  /** @type {string[]} */
  const methods = [];
  w.appConfirm = () => Promise.resolve(true);
  w.appToast = /** @param {string} message */ (message) => messages.push(message);
  const episode = {
    id: 90,
    title: 'Result',
    status: 'unprocessed',
    guid: '..',
    description: 'Description',
  };
  const originalCard = htmlElement(w.document, '#card-90').cloneNode(true);
  /** @param {string} title */
  const page = (title) => {
    const card = originalCard.cloneNode(true);
    assert.ok(card instanceof w.HTMLElement);
    htmlElement(card, '[data-description-toggle]').textContent = title;
    return { episodes: [{ ...episode, title }], html: card.outerHTML, total: 1, has_more: false };
  };
  w.fetch = (_url, options) => {
    methods.push(options?.method ?? 'GET');
    return Promise.resolve(Response.json(options?.method ? { status: 'deleted' } : page('Result')));
  };
  w.eval(fs.readFileSync('app/web/static/js/episodes.js', 'utf8'));
  assert.ok(hasEpisodeControls(w));
  await w.deleteEpisode(90); // There is deliberately no btn-delete-90 element.
  assert(methods.includes('DELETE'));
  assert(messages.some((m) => m.includes('removal requested')));

  /** @type {(response: Response) => void} */
  let releaseOld = () => assert.fail('Expected a pending search request');
  w.fetch = (url) => {
    assert.ok(typeof url === 'string');
    if (url.includes('search=older'))
      return new Promise((resolve) => {
        releaseOld = resolve;
      });
    return Promise.resolve(Response.json(page('Latest result')));
  };
  const older = w.performServerSearch('older');
  await w.performServerSearch('newer');
  releaseOld(Response.json(page('Stale result')));
  await older;
  assert(htmlElement(w.document, '#episodes-grid').textContent.includes('Latest result'));
  assert(!htmlElement(w.document, '#episodes-grid').textContent.includes('Stale result'));

  w.fetch = () => Promise.resolve(Response.json({ html: '<b>incomplete</b>', total: 2 }));
  await w.performServerSearch('broken');
  assert(htmlElement(w.document, '#episodes-grid').textContent.includes('Latest result'));
  assert.equal(htmlElement(w.document, '#episodes-grid').getAttribute('aria-busy'), 'false');
  assert(messages.includes('Invalid episode response.'));

  w.fetch = () =>
    Promise.resolve(Response.json({ detail: 'Forbidden by ownership policy' }, { status: 403 }));
  messages.length = 0;
  await w.deleteEpisode(90);
  assert.deepEqual(messages, ['Forbidden by ownership policy']);

  const descriptionToggle = htmlElement(w.document, '[data-description-toggle]');
  w.toggleDescription(90);
  assert.equal(descriptionToggle.getAttribute('aria-expanded'), 'true');
  assert(htmlElement(w.document, '#episode-description-90').classList.contains('expanded'));
  assert.equal(
    htmlElement(w.document, '#episode-search').getAttribute('aria-label'),
    'Search episodes',
  );
  const toggle = htmlElement(w.document, '[aria-controls="settings-form"]');
  w.toggleProcessingSettings(toggle);
  assert.equal(toggle.getAttribute('aria-expanded'), 'true');
  assert.equal(htmlElement(w.document, '#action-sheet').tagName, 'DIALOG');
  dom.window.close();
}
run().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
