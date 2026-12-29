import { readFileSync } from 'node:fs';
import { describe, expect, it } from 'vitest';

const sw = readFileSync(new URL('../public/sw.js', import.meta.url), 'utf8');
const main = readFileSync(new URL('./main.tsx', import.meta.url), 'utf8');

describe('dashboard service worker', () => {
  it('never serves a cached navigation document', () => {
    // A rebuilt dashboard is a different document. If the worker answered a
    // navigation from cache, the owner kept seeing a UI that no longer
    // existed on disk — that was a real, screenshot-proven defect.
    expect(sw).toContain("cache: 'no-store'");
    const fetchBlock = sw.slice(sw.indexOf('const response = await fetch'));
    expect(fetchBlock).toContain("isNavigation ? { cache: 'no-store' } : undefined");
    expect(fetchBlock).toContain('if (isHashedAsset && response.ok');
  });

  it('purges the cache generation that cached the shell', () => {
    // The build replaces this marker with a hash of the asset manifest, so a
    // new build can never reuse the previous generation's cache.
    expect(sw).toContain("const CACHE_VERSION = 'xgpt-shell-v1';");
    expect(sw).toContain('const BUILD_ASSETS = [];');
    const config = readFileSync(new URL('../vite.config.ts', import.meta.url), 'utf8');
    expect(config).toContain("const CACHE_VERSION = 'xgpt-shell-v1';");
    expect(config).toContain('const BUILD_ASSETS = [];');
  });

  it('stamps the worker this build emitted, not a hardcoded dist/', () => {
    // The stamping plugin used to read `process.cwd()/dist/sw.js` while Vite
    // wrote the worker somewhere else, so every build with another --outDir
    // (CI, the Android capsule bundle, a preview directory) failed in
    // closeBundle after a successful bundle and the old dist stayed live.
    const config = readFileSync(new URL('../vite.config.ts', import.meta.url), 'utf8');
    expect(config).not.toContain("resolve(process.cwd(), 'dist/sw.js')");
    expect(config).toContain('configResolved(config)');
    expect(config).toContain('resolve(config.root, config.build.outDir)');
    expect(config).toContain('resolve(outDir, \'sw.js\')');
  });

  it('reloads once when a new worker takes control', () => {
    expect(main).toContain("addEventListener('controllerchange'");
    expect(main).toContain('sessionStorage.getItem(key)');
    expect(main).toContain('window.location.reload()');
  });
});
