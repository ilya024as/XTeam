#!/usr/bin/env node
/**
 * Write dist/build-info.json so a stale build is detectable by content.
 *
 * The deployment guard used to trust file timestamps: a `dist` touched after
 * the sources looked "current" even when it had been produced from different
 * source text. That is exactly how a live dashboard can serve an old shell
 * while every check stays green.
 *
 * This script hashes `src/**` (path + bytes, sorted) with SHA-256 and records
 * it next to the build. `xgpt_os.core.runtime_truth` recomputes the same hash
 * and reports a mismatch as a hard failure.
 */

import { createHash } from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';

const frontend = path.resolve(path.dirname(new URL(import.meta.url).pathname), '..');
const src = path.join(frontend, 'src');
const dist = path.join(frontend, 'dist');
const SUFFIXES = new Set(['.ts', '.tsx', '.css']);

function collect(root) {
  const files = [];
  const walk = (dir) => {
    for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
      const full = path.join(dir, entry.name);
      if (entry.isDirectory()) {
        walk(full);
      } else if (entry.isFile() && SUFFIXES.has(path.extname(entry.name))) {
        files.push(full);
      }
    }
  };
  walk(root);
  files.sort();
  return files;
}

function fingerprint(root) {
  const hash = createHash('sha256');
  for (const file of collect(root)) {
    const rel = path.relative(root, file).split(path.sep).join('/');
    const body = fs.readFileSync(file);
    hash.update(rel);
    hash.update('\0');
    hash.update(String(body.length));
    hash.update('\0');
    hash.update(body);
    hash.update('\0');
  }
  return { srcHash: hash.digest('hex'), files: collect(root).length };
}

if (!fs.existsSync(src)) {
  console.error(`stamp-build: missing ${src}`);
  process.exit(1);
}
if (!fs.existsSync(path.join(dist, 'index.html'))) {
  console.error('stamp-build: run this after `vite build` (no dist/index.html)');
  process.exit(1);
}

const { srcHash, files } = fingerprint(src);
const version = JSON.parse(
  fs.readFileSync(path.join(frontend, 'package.json'), 'utf8'),
).version;
const payload = {
  srcHash,
  files,
  version,
  builtAt: new Date().toISOString(),
};
fs.writeFileSync(
  path.join(dist, 'build-info.json'),
  `${JSON.stringify(payload, null, 2)}\n`,
  'utf8',
);
console.log(`stamp-build: ${files} source files → ${srcHash.slice(0, 16)}`);
