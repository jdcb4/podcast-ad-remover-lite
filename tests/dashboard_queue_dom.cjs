const assert = require('node:assert/strict');
const fs = require('node:fs');
const { JSDOM } = require('jsdom');
async function testQueue() {
  const dom = new JSDOM(
    '<section id="dashboard-queue-region"><div id="queue-content">Prior</div><span id="queue-total-count">1 item</span><p id="queue-refresh-status"></p></section><input type="checkbox" checked id="auto-refresh-toggle"><input value="5" id="refresh-interval"><span id="refresh-countdown"></span>',
    { url: 'http://testserver/', runScripts: 'outside-only' },
  );
  const w = dom.window;
  try {
    let tick = () => {};
    /** @param {unknown} handler
     * @returns {handler is () => void} */
    function isTick(handler) {
      return typeof handler === 'function';
    }
    /** @param {TimerHandler} handler */
    function capture(handler) {
      if (isTick(handler)) tick = handler;
      return 1;
    }
    w.setInterval = capture;
    const payload = String(fs.readFileSync(0, 'utf8'));
    const replies = [
      payload,
      '{"items":"bad"}',
      payload.replace('"progress": 20', '"progress": 201'),
      '{"total":1,"items":[]}',
      payload,
      '{"items":[],"total":0}',
      '{}',
    ];
    w.fetch = () =>
      Promise.resolve(
        new Response(replies.shift(), { headers: { 'Content-Type': 'application/json' } }),
      );
    w.eval(fs.readFileSync('app/web/static/js/dashboard-refresh.js', 'utf8'));
    const status = w.document.getElementById('queue-refresh-status');
    const queue = w.document.getElementById('queue-content');
    const region = w.document.getElementById('dashboard-queue-region');
    assert.ok(status && queue && region);
    async function refresh() {
      for (let i = 0; i < 5; i++) tick();
      await new Promise((resolve) => setImmediate(resolve));
    }
    await refresh();
    assert.match(queue.textContent, /Episode/);
    for (let i = 0; i < 3; i++) {
      await refresh();
      assert.match(queue.textContent, /Episode/);
      assert.match(status.textContent, /failed/);
      assert.equal(status.classList.contains('hidden'), false);
    }
    await refresh();
    assert.equal(status.textContent, '');
    await refresh();
    assert.equal(queue.childElementCount, 0);
    assert.ok(region.classList.contains('hidden'));
    await refresh();
    assert.equal(region.classList.contains('hidden'), false);
    assert.match(status.textContent, /failed/);
  } finally {
    w.close();
  }
}
testQueue().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
