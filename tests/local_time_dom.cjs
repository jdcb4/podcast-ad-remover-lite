const { JSDOM } = require('jsdom');
const fs = require('node:fs');
const assert = require('node:assert/strict');

const { htmlElement } = require('./dom_helpers.cjs');

function loadFixture() {
  /** @type {unknown} */
  const payload = JSON.parse(fs.readFileSync(0, 'utf8'));
  assert.ok(typeof payload === 'object' && payload !== null);
  assert.ok('zone' in payload && typeof payload.zone === 'string');
  assert.ok('legacy' in payload && typeof payload.legacy === 'string');
  assert.ok('views' in payload && typeof payload.views === 'object' && payload.views !== null);
  const { views, zone, legacy } = payload;
  assert.ok('mine' in views && typeof views.mine === 'string');
  assert.ok('library' in views && typeof views.library === 'string');
  return { zone, legacy, views: { mine: views.mine, library: views.library } };
}

async function run() {
  const payload = loadFixture();
  const dom = new JSDOM(payload.views.mine, {
    url: 'http://testserver/?view=mine',
    runScripts: 'outside-only',
  });
  const w = dom.window;
  try {
    assert.equal(w.Intl.DateTimeFormat().resolvedOptions().timeZone, payload.zone);
    const legacy = w.document.createElement('aside');
    legacy.innerHTML = payload.legacy;
    w.document.body.append(legacy);
    const originalLegacy = legacy.textContent;
    assert(originalLegacy.includes('timezone unknown'));
    const dates = () => [
      ...w.document.querySelectorAll('#dashboard-podcast-results time[data-lt]'),
    ];
    const firstDate = () => htmlElement(w.document, '#dashboard-podcast-results time[data-lt]');
    const fallback = firstDate().textContent;
    w.eval(fs.readFileSync('app/web/static/js/local-time.js', 'utf8'));
    w.eval(fs.readFileSync('app/web/static/js/dashboard-refresh.js', 'utf8'));
    await new Promise((resolve) => w.addEventListener('load', resolve, { once: true }));
    const expected = firstDate().textContent;
    assert.notEqual(expected, fallback, 'the fixture must cross a UTC/local date boundary');
    function checkDates() {
      const displayed = dates();
      assert.ok(displayed.length > 0);
      for (const el of displayed) {
        assert.equal(el.textContent, expected);
        assert.ok(el instanceof w.HTMLTimeElement);
        assert(el.title.includes('UTC:'));
      }
      assert.equal(
        legacy.textContent,
        originalLegacy,
        'unknown historical times must stay unchanged',
      );
      assert.equal(legacy.querySelector('time'), null);
    }
    checkDates();
    w.fetch = (url) => {
      assert.ok(typeof url === 'string');
      const view = new URL(url, w.location.href).searchParams.get('view');
      assert.ok(view === 'mine' || view === 'library');
      return Promise.resolve(new Response(payload.views[view]));
    };
    function changed() {
      return new Promise((resolve, reject) => {
        const timeout = setTimeout(
          () => reject(new Error('Dashboard view failed to update')),
          3000,
        );
        w.document.addEventListener(
          'dashboard-library-results-changed',
          (event) => {
            clearTimeout(timeout);
            resolve(event);
          },
          { once: true },
        );
      });
    }
    for (const view of ['library', 'mine']) {
      const next = changed();
      htmlElement(w.document, `[data-library-view-link="${view}"]`).click();
      await next;
      assert.equal(htmlElement(w.document, '#dashboard-podcast-results').dataset.libraryView, view);
      checkDates();
    }
    const back = changed();
    w.history.back();
    await back;
    assert.equal(
      htmlElement(w.document, '#dashboard-podcast-results').dataset.libraryView,
      'library',
    );
    checkDates();
  } finally {
    dom.window.close();
  }
}
run().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
