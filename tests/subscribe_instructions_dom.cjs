const assert = require('node:assert/strict');
const fs = require('node:fs');
const { JSDOM } = require('jsdom');

const page = new JSDOM(fs.readFileSync(0, 'utf8'), { runScripts: 'outside-only' });
const { document } = page.window;
try {
  const script = 'app/web/static/js/subscribe-instructions.js';
  assert.ok(document.querySelector('script[src^="/static/js/subscribe-instructions.js"]'));
  page.window.eval(fs.readFileSync(script, 'utf8'));
  const input = document.getElementById('feedUrl');
  const error = document.getElementById('copyError');
  const feedback = document.getElementById('copyFeedback');
  const button = document.getElementById('copyBtn');
  assert.ok(input instanceof page.window.HTMLInputElement && error && feedback && button);
  const action = button.getAttribute('onclick');
  assert.ok(action);
  for (const success of [false, true]) {
    document.execCommand = (command) => command === 'copy' && success;
    page.window.eval(action);
    assert.equal(error.classList.contains('hidden'), success);
    assert.equal(feedback.classList.contains('hidden'), !success);
    assert.equal(input.selectionStart, 0);
    assert.equal(input.selectionEnd, input.value.length);
    assert.equal(input.value, 'https://example.com/feed.xml?token=fixture');
  }
  assert.match(error.textContent, /Could not copy automatically/);
} finally {
  page.window.close();
}
