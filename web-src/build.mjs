// Frontend build: esbuild → ../web/app (ES modules with code splitting). three.js comes from a CDN through the importmap.
// Usage: npm install && npm run build
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';
const here = p => fileURLToPath(new URL(p, import.meta.url));
const require = createRequire(import.meta.url);
let esbuild;
try { esbuild = require('esbuild'); } catch { esbuild = require('/opt/npm-tools/node_modules/esbuild/lib/main.js'); }
const { build } = esbuild;
import fs from 'node:fs';
const out = here('../web/app/');
fs.rmSync(out, { recursive: true, force: true });
const t = Date.now();
const r = await build({
  entryPoints: ['src/main.jsx'], bundle: true, splitting: true, format: 'esm', outdir: out,
  minify: true, sourcemap: false, target: ['chrome110'], jsx: 'automatic', loader: { '.js': 'jsx', '.woff2': 'file' }, assetNames: '[name]',
  external: ['three', 'three/addons/*', '/*.svg'], nodePaths: [here('./node_modules'), '/opt/npm-tools/node_modules'], metafile: true,
  define: { 'process.env.NODE_ENV': '"production"' }, logLevel: 'warning', chunkNames: 'chunk-[hash]',
});
fs.copyFileSync('src/fonts/OFL.txt', here('../web/app/golos-text-OFL.txt'));
fs.copyFileSync('index.html', here('../web/index.html'));
fs.copyFileSync('logo.svg', here('../web/logo.svg'));
fs.copyFileSync('loader.svg', here('../web/loader.svg'));
const sizes = Object.entries(r.metafile.outputs).map(([f, o]) => `${f.split('/').pop()} ${(o.bytes / 1024).toFixed(0)} KB`);
console.log(`built in ${Date.now() - t} ms:\n  ` + sizes.join('\n  '));
