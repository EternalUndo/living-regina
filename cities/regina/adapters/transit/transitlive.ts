import { defineAdapter } from '../../../../server/src/core/adapter.ts';
import { inBounds, type Entity } from '../../../../shared/model.ts';
import { gtfsRoutes, type GtfsRoute } from '../../../../server/src/adapters/transit/_gtfs.ts';

/**
 * Regina Transit buses from Transit Live (transitlive.com), the map the agency's riders use. Regina Transit publishes no
 * GTFS-realtime feed, so this reads the GeoJSON the Transit Live map itself loads. It is unofficial and its robots.txt
 * disallows /json/: the owner accepted that for a private deployment. Polled once for every viewer, every 15 s.
 *
 * Each feature: properties { b: bus number, r: route number, line: route name, dir: heading in degrees, speed (km/h),
 * offset }, geometry Point [lon, lat] as strings. Route colours come from the City's static GTFS, matched on the short name.
 */
const URL = 'https://transitlive.com/json/buses.js';
const GTFS = 'https://openregina.ca/dataset/d6ad08ca-9a88-4683-a8bf-cc2d13e0c67f/resource/1509058a-409b-44b2-8e7e-e7b6056eff16/download/google_transit.zip';
const ID = 'transitlive';
let routes: { at: number; byShort: Record<string, GtfsRoute> } | undefined;

type Bus = { properties: { b: number; r: number | string; line?: string; dir?: number; speed?: number }; geometry: { coordinates: [string, string] } };

export default defineAdapter({
  id: ID,
  intervalMs: 15e3,
  staleAfterMs: 120e3,
  async poll(ctx) {
    const now = Date.now();
    if (!routes || now - routes.at > 24 * 3600e3) {
      const r = await ctx.buffer(GTFS, { timeoutMs: 60e3 }).then(gtfsRoutes).catch(() => undefined);
      const byShort: Record<string, GtfsRoute> = {};
      for (const x of Object.values(r ?? {})) if (x.short) byShort[x.short] = x;
      routes = r ? { at: now, byShort } : { at: now - 23 * 3600e3, byShort: routes?.byShort ?? {} };
    }
    const d = await ctx.json<Bus[]>(URL, { timeoutMs: 12e3 });
    if (!Array.isArray(d)) throw new Error('Transit Live: unexpected response');
    const out: Entity[] = [];
    for (const f of d) {
      const p = f.properties ?? ({} as Bus['properties']), c = f.geometry?.coordinates;
      const lon = parseFloat(c?.[0]), lat = parseFloat(c?.[1]);
      if (p.b == null || !Number.isFinite(lat) || !Number.isFinite(lon) || !inBounds(lat, lon, 0.05)) continue;
      const short = String(p.r ?? ''), r = routes.byShort[short];
      out.push({
        // Transit Live gives no per-bus timestamp; the fetch time stands in
        id: `${ID}:${p.b}`, kind: 'bus', source: ID, basis: 'observed', label: short ? `Route ${short}` : 'Regina Transit',
        lat, lon, heading: typeof p.dir === 'number' ? p.dir : undefined,
        speed: typeof p.speed === 'number' ? p.speed / 3.6 : undefined, t: now, expires: now + 90e3,
        props: {
          route: short || undefined, routeName: p.line || r?.name || undefined, agency: 'Regina Transit', vehicle: String(p.b),
          color: r?.color, url: 'https://transitlive.com',
        },
      });
    }
    if (!out.length && d.length) throw new Error('Transit Live: no buses inside the city');
    ctx.setEntities(out);
  },
});
