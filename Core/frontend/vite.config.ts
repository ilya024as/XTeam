import { createHash } from 'node:crypto';
import { readFileSync, writeFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { defineConfig } from 'vitest/config';
import react from '@vitejs/plugin-react';
import type { Plugin } from 'vite';

const apiTarget = process.env.XGPT_DEV_API_TARGET ?? 'http://127.0.0.1:41813';

function shellPrecachePlugin(): Plugin {
  let buildAssets: string[] = [];
  // The real output directory, resolved from the active config. Reading a
  // hardcoded `dist/` made every build with another `--outDir` (CI, the
  // Android capsule bundle, a preview directory) fail in closeBundle: it
  // stamped the *previous* dist/sw.js again, never the file just emitted.
  let outDir = resolve(process.cwd(), 'dist');
  return {
    name: 'xgpt-shell-precache',
    apply: 'build',
    configResolved(config) {
      outDir = resolve(config.root, config.build.outDir);
    },
    generateBundle(_options, bundle) {
      buildAssets = Object.values(bundle)
        .filter((item) => item.fileName.startsWith('assets/') && (
          item.type === 'chunk' || (item.type === 'asset' && item.fileName.endsWith('.css'))
        ))
        .map((item) => `/${item.fileName}`)
        .sort();
    },
    closeBundle() {
      const serviceWorkerPath = resolve(outDir, 'sw.js');
      const source = readFileSync(serviceWorkerPath, 'utf8');
      const cacheHash = createHash('sha256').update(buildAssets.join('\n')).digest('hex').slice(0, 10);
      const updated = source
        .replace("const CACHE_VERSION = 'xgpt-shell-v1';", `const CACHE_VERSION = 'xgpt-shell-${cacheHash}';`)
        .replace('const BUILD_ASSETS = [];', `const BUILD_ASSETS = ${JSON.stringify(buildAssets)};`);
      // A no-op replace means the worker this build emitted is not the pristine
      // template (already stamped). Fail loudly with the path, because shipping
      // an unstamped precache list silently breaks offline shell updates.
      if (updated === source) {
        throw new Error(
          `Could not inject the XGPT shell precache manifest into ${serviceWorkerPath}`,
        );
      }
      writeFileSync(serviceWorkerPath, updated, 'utf8');
    },
  };
}

export default defineConfig({
  plugins: [react(), shellPrecachePlugin()],
  server: {
    host: '0.0.0.0',
    port: 5173,
    strictPort: true,
    allowedHosts: true,
    proxy: {
      '/api': {
        target: apiTarget,
        changeOrigin: true,
      },
      '/healthz': {
        target: apiTarget,
        changeOrigin: true,
      },
    },
  },
  build: {
    sourcemap: false,
    assetsDir: 'assets',
  },
  test: {
    environment: 'node',
    // Android/Termux workers start slowly when many files run in parallel.
    testTimeout: 15000,
    // Isolation stays ON (the conservative default). It was disabled for
    // speed in N.19–N.21 (34.8 s -> 14.4/17.3 s), but at gate9 the full
    // suite intermittently failed two BrainPanel tests: with a shared
    // module registry, BrainPanel.test.tsx sometimes received the REAL
    // ./api module (cached by an api.*.test.ts file in the same worker)
    // instead of its mock, so api.brain() hit the network and the tabs
    // never rendered — while the same file passed standalone, paired,
    // and under `--isolate` (qa/frontend-gate9.log vs
    // qa/frontend-isolate-test.log, 211/211 isolated). Correctness over
    // speed: do not re-disable without a per-file mock registry fix.
    isolate: true,
  },
});
