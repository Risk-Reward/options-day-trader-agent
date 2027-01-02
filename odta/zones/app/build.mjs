// Writes the finished page to ../web, so that the laptop needs Python only.
import {build} from 'esbuild';
import {cp, rm} from 'node:fs/promises';

const out = '../web';
await rm(out, {recursive: true, force: true});
await build({
  entryPoints: {app: 'main.jsx'},
  outdir: out,
  bundle: true,
  minify: true,
  jsx: 'automatic',
  format: 'esm',
  target: ['safari17', 'chrome120'],
  define: {'process.env.NODE_ENV': '"production"'},
  loader: {'.woff2': 'file'},
  assetNames: '[name]',
  legalComments: 'linked',
});
await cp('index.html', `${out}/index.html`);
