// Each template can load its classic scripts independently, without a module loader.
const fs = require('node:fs');
const path = require('node:path');
const { buildSync } = require('esbuild');
const destination = 'app/web/static/js';
const write = process.argv.includes('--write');
const entries = fs
  .readdirSync('frontend')
  .filter((name) => name.endsWith('.ts') && !name.endsWith('.d.ts'))
  .sort();
if (!entries.length) throw new Error('No browser entry points found');
const { outputFiles } = buildSync({
  entryPoints: entries.map((name) => path.join('frontend', name)),
  bundle: true,
  write: false,
  outdir: destination,
  platform: 'browser',
  format: 'iife',
  charset: 'utf8',
  target: 'es2022',
  banner: { js: '// Generated from frontend/ by npm run build:browser.' },
});
const expected = new Set(outputFiles.map((f) => path.basename(f.path)));
for (const name of fs.readdirSync(destination)) {
  if (name.endsWith('.js') && !expected.has(name))
    throw new Error('Unexpected browser asset: ' + name);
}
for (const output of outputFiles) {
  if (write) fs.writeFileSync(output.path, output.contents);
  else if (!fs.existsSync(output.path) || !fs.readFileSync(output.path).equals(output.contents)) {
    throw new Error(
      'Stale browser asset ' + path.basename(output.path) + '. Run npm run build:browser.',
    );
  }
}
