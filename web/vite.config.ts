import { defineConfig, type Plugin } from 'vite';
import { cpSync, createReadStream, existsSync, readFileSync, statSync } from 'node:fs';
import { join, normalize, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { CITY, ENGINE } from '../shared/city.ts';
const root = fileURLToPath(new URL('.', import.meta.url)), repo = join(root, '..');
const cityDir = join(repo, 'cities', CITY.id), cityStatic = join(cityDir, 'static'), out = join(root, '../dist');
const tiles = join(process.env.TILES_DIR ? resolve(repo, process.env.TILES_DIR) : join(root, 'public'), 'city');
const esc = (s: string) => s.replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' })[c]!);
// a plain horizon for a city that has not drawn its own skyline for the loading screen
const BOOT = '<svg viewBox="0 0 560 150" aria-hidden="true"><path class="ghost" pathLength="1" d="M0 128H560"/><path class="ink" pathLength="1" d="M0 128H560"/><path class="sea" d="M40 138q14-5 28 0t28 0M150 141q14-5 28 0t28 0 28 0M300 138q14-5 28 0t28 0M420 141q14-5 28 0t28 0 28 0"/></svg>';
const MIME: Record<string, string> = { '.jpg': 'image/jpeg', '.png': 'image/png', '.webp': 'image/webp', '.svg': 'image/svg+xml', '.mp4': 'video/mp4', '.json': 'application/json', '.ico': 'image/x-icon', '.txt': 'text/plain' };

/** The city in use (CITY, boston when unset): its facts inlined for the browser, its words in the page, its own static files served and shipped. */
const city: Plugin = {
  name: 'city',
  config: () => ({ define: { __CITY__: JSON.stringify(CITY) } }),
  transformIndexHtml(html) {
    const boot = existsSync(join(cityDir, 'boot.svg')) ? readFileSync(join(cityDir, 'boot.svg'), 'utf8').trim() : BOOT;
    // what search engines and link previews read: the site and who made it, as schema.org data (%PUBLIC_URL% is filled in by the server)
    const ld = JSON.stringify({ '@context': 'https://schema.org', '@type': 'WebSite', name: CITY.title, description: CITY.description, url: '%PUBLIC_URL%/', ...(CITY.by ? { author: { '@type': 'Person', name: CITY.by.name, ...(CITY.by.url ? { url: CITY.by.url } : {}) } } : {}), ...(CITY.credit !== false ? { isPartOf: { '@type': 'WebSite', name: ENGINE.world[0], url: ENGINE.world[1] } } : {}) }).replace(/</g, '\\u003c');
    // the same credit About gives, for a reader without scripts
    const link = (t: string, u?: string) => (u ? `<a href="${esc(u)}">${esc(t)}</a>` : esc(t)), on = CITY.credit !== false;
    const by = [CITY.by ? `By ${link(CITY.by.name, CITY.by.url)}.` : '', on && CITY.repo !== ENGINE.repo ? `Built on ${link(ENGINE.title, ENGINE.repo)}.` : '', on ? `Part of ${link(...ENGINE.world)}.` : ''].filter(Boolean).join(' ');
    return html.replaceAll('%CITY_TITLE%', esc(CITY.title)).replaceAll('%CITY_NAME%', esc(CITY.name)).replaceAll('%CITY_REGION%', esc(CITY.region)).replaceAll('%CITY_DESC%', esc(CITY.description)).replaceAll('%CITY_PICTURE%', esc(CITY.text?.picture ?? CITY.title)).replaceAll('%CITY_LD%', () => ld).replaceAll('%CITY_BY%', () => (by ? `<p>${by}</p>` : '')).replaceAll('%CITY_BOOT%', boot);
  },
  configureServer(s) {
    // the baked tiles, kept gzipped on disk
    s.middlewares.use('/city', (req, res, next) => {
      const p = join(tiles, (req.url ?? '').split('?')[0]);
      const z = p + '.gz';
      if (existsSync(z)) { res.setHeader('content-encoding', 'gzip'); res.setHeader('content-type', 'application/octet-stream'); createReadStream(z).pipe(res); }
      else if (existsSync(p) && p.includes('.')) { res.setHeader('content-type', p.endsWith('.json') ? 'application/json' : 'application/octet-stream'); createReadStream(p).pipe(res); }
      else { res.statusCode = 404; res.end(); }
    });
    // the city's own pictures and film
    s.middlewares.use((req, res, next) => {
      const rel = normalize(decodeURIComponent((req.url ?? '').split('?')[0])).replace(/^([/\\])+/, ''), p = join(cityStatic, rel);
      if (!rel || rel.includes('..') || !p.startsWith(cityStatic) || !existsSync(p) || !statSync(p).isFile()) return next();
      const ext = /\.[a-z0-9]+$/i.exec(p)?.[0].toLowerCase() ?? ''; res.setHeader('content-type', MIME[ext] ?? 'application/octet-stream'); createReadStream(p).pipe(res);
    });
  },
  closeBundle() { if (existsSync(cityStatic)) cpSync(cityStatic, out, { recursive: true }); },
};

/**
 * Serving under a sub-path (APP_BASE=/living/, behind a proxy that strips it). The engine writes its own addresses as
 * absolute paths ('/api/…', '/city/…', '/media/…'), so the build prefixes those string literals; the server is unchanged.
 */
const BASE = (process.env.APP_BASE ?? '/').replace(/\/?$/, '/');
const ABS = /(['"`])\/(api|city|media)\//g, prefix = (s: string) => s.replace(ABS, (_, q, p) => `${q}${BASE}${p}/`);
const base: Plugin = {
  name: 'base-path',
  enforce: 'pre',
  transform(code, id) { return BASE !== '/' && id.startsWith(join(root, 'src')) && /\.[cm]?[jt]s$/.test(id) ? { code: prefix(code), map: null } : undefined; },
  transformIndexHtml: { order: 'pre', handler: (html) => (BASE !== '/' ? prefix(html) : html) },
};

export default defineConfig({
  root,
  base: BASE,
  publicDir: join(root, 'static'),
  build: { outDir: out, emptyOutDir: true, target: 'es2022', chunkSizeWarningLimit: 1200 },
  server: { port: 5173, host: true, proxy: { '/api': 'http://localhost:8787' } },
  plugins: [base, city],
});
