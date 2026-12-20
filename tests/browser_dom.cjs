const { JSDOM } = require('jsdom');
const fs = require('node:fs');
const assert = require('node:assert/strict');
const tick = () => new Promise((resolve) => setImmediate(resolve));

async function exercise() {
  const dom = new JSDOM(
    `<button id="before"></button><section id="toast-region"></section>
 <dialog id="app-dialog-overlay"><h2 id="app-dialog-title"></h2><p id="app-dialog-message"></p><div id="app-dialog-prompt-wrap"><input id="app-dialog-input"></div><button id="app-dialog-confirm"></button><button id="app-dialog-cancel"></button></dialog>
 <input id="search-input" value="Show"><button id="search-podcasts"></button><div id="search-results" data-retention-limit="4"></div>
 <div id="log_container"><pre id="log_content"></pre></div><input id="log_filter"><select id="log_level"></select><input type="checkbox" id="auto_refresh"><span id="countdown"></span><button id="copy-logs"></button><button id="refresh-logs"></button><button id="logs-bottom"></button>
 <input type="checkbox" id="auto-refresh-toggle" checked><input id="refresh-interval" value="5"><span id="refresh-countdown"></span><span id="queue-refresh-status"></span>
 <div data-storage-breakdown></div><span data-next-feed-check></span><span data-next-retry></span>`,
    { url: 'http://testserver/', runScripts: 'outside-only' },
  );
  const w = dom.window,
    d = w.document;
  /** @param {string} name */
  function load(name) {
    w.eval(fs.readFileSync('app/web/static/js/' + name + '.js', 'utf8'));
  }
  try {
    const hostile = '<img src=x onerror=alert(1)>';
    const trigger = d.getElementById('before');
    const dialog = d.querySelector('dialog');
    const field = d.querySelector('#app-dialog-input');
    const query = d.getElementById('search-input');
    const logs = d.getElementById('log_content');
    assert.ok(trigger && dialog && field instanceof w.HTMLInputElement && query && logs);
    dialog.showModal = () => {
      dialog.open = true;
    };
    dialog.close = () => {
      dialog.open = false;
    };
    load('notifications');
    trigger.focus();
    w.eval(
      "appPrompt('Name',{defaultValue:'text'}).then(value=>{document.body.dataset.result=value})",
    );
    assert.equal(d.activeElement, field);
    field.dispatchEvent(new w.KeyboardEvent('keydown', { key: 'Enter', bubbles: true }));
    await tick();
    assert.equal(d.body.dataset.result, 'text');
    assert.equal(field.value, '');
    assert.equal(d.activeElement, trigger);
    w.eval("appConfirm('Remove?').then(value=>{document.body.dataset.result=String(value)})");
    d.dispatchEvent(new w.KeyboardEvent('keydown', { key: 'Escape' }));
    await tick();
    assert.equal(d.body.dataset.result, 'false');
    assert.equal(dialog.open, false);
    assert.equal(d.activeElement, trigger);
    load('dashboard');
    w.fetch = () =>
      Promise.resolve(
        Response.json([
          { title: hostile, description: hostile, feed_url: 'https://feed.example/1', image: null },
        ]),
      );
    query.dispatchEvent(new w.KeyboardEvent('keydown', { key: 'Enter', bubbles: true }));
    await tick();
    assert.equal(d.querySelector('#search-results h4')?.textContent, hostile);
    assert.equal(d.querySelector('#search-results p')?.textContent, hostile);
    assert.equal(d.querySelector('#search-results [onerror]'), null);
    assert.ok(d.querySelector('#search-results option[value="4"]'));
    w.fetch = () => Promise.resolve(Response.json({ detail: hostile }, { status: 400 }));
    d.getElementById('search-podcasts')?.click();
    await tick();
    assert.equal(d.querySelector('#search-results')?.textContent, hostile);
    assert.equal(d.querySelector('#search-results img'), null);
    logs.textContent = 'ERROR ' + hostile;
    load('logs');
    assert.equal(logs.querySelector('.log-error')?.textContent, 'ERROR ' + hostile);
    assert.equal(logs.querySelector('img'), null);
    w.eval('window.setInterval=fn=>{window.tick=fn;return 1}');
    load('queue');
    const instant = '2026-01-01T12:00:00Z';
    const payload = {
      queue: [],
      operation_status: {
        disk: {
          free_display: '10 GB',
          used_percent: 20,
          breakdown: [{ label: hostile, display: '1 B', bytes: 1 }],
        },
        worker: { label: 'Ready' },
        active_job: null,
        next_feed_check: instant,
        next_retry: { next_run_at: instant },
        load_average: null,
        memory: null,
      },
    };
    w.fetch = () => Promise.resolve(Response.json(payload));
    w.eval('for(let i=0;i<5;i++)window.tick()');
    await tick();
    assert.equal(d.querySelector('[data-next-retry]')?.textContent, 'Retry: ' + instant);
    assert.equal(d.querySelector('[data-storage-breakdown] span')?.textContent, hostile);
    assert.equal(d.querySelector('[data-storage-breakdown] img'), null);
    w.fetch = () => Promise.resolve(Response.json({ queue: [] }));
    w.eval('for(let i=0;i<5;i++)window.tick()');
    await tick();
    assert.match(d.getElementById('queue-refresh-status')?.textContent ?? '', /failed/);
    assert.equal(d.querySelector('[data-storage-breakdown] span')?.textContent, hostile);
  } finally {
    w.close();
  }
}
exercise().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
