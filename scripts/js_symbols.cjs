// Index enclosing scopes for the quality gate using the same parser as checkJs.
// @ts-check
const ts = require('typescript');
const fs = require('node:fs');

/** @param {string} filename */
function scopes(filename) {
  const tree = ts.createSourceFile(
    filename,
    fs.readFileSync(filename, 'utf8'),
    ts.ScriptTarget.Latest,
    true,
  );
  /** @type {[number, number, string][]} */
  const result = [];
  /** @param {ts.Node} node @param {string} parent */
  function visit(node, parent) {
    let name = parent;
    if (ts.isFunctionLike(node) || ts.isClassDeclaration(node)) {
      const binding = ts.isVariableDeclaration(node.parent) ? node.parent.name : node.name;
      const label = binding?.getText(tree) ?? node.getText(tree).split('\n')[0]?.slice(0, 80);
      name = parent + '/' + label;
      result.push([
        tree.getLineAndCharacterOfPosition(node.getStart(tree)).line + 1,
        tree.getLineAndCharacterOfPosition(node.end).line + 1,
        name,
      ]);
    }
    ts.forEachChild(node, (child) => visit(child, name));
  }
  visit(tree, '');
  return result;
}
console.log(
  JSON.stringify(Object.fromEntries(process.argv.slice(2).map((file) => [file, scopes(file)]))),
);
