const assert = require('node:assert/strict');

/**
 * @param {ParentNode} root
 * @param {string} selector
 */
function element(root, selector) {
  const node = root.querySelector(selector);
  assert.ok(node, 'Missing element ' + selector);
  return node;
}

/**
 * @param {ParentNode} root
 * @param {string} selector
 */
function htmlElement(root, selector) {
  const node = element(root, selector);
  const view = node.ownerDocument.defaultView;
  assert.ok(view && node instanceof view.HTMLElement, 'Expected HTML element ' + selector);
  return node;
}

module.exports = { element, htmlElement };
