import { existsSync, readFileSync, statSync } from 'node:fs';
import { join } from 'node:path';
import { csv, defineAdapter } from '../../../../server/src/core/adapter.ts';
import type { CityEvent } from '../../../../shared/model.ts';

/**
 * Building permits the City issued in the last 14 days (City of Regina Building Permit Report, Open Government Licence –
 * Regina; rebuilt nightly by cities/regina/permits/build.py into .geo/regina/permits/permits.csv). New buildings,
 * demolitions and anything of $500,000 or more are City activity; the rest sit quietly on the Development layer.
 * Owners are never named (the build drops them); contractors are businesses and are shown.
 */
const FILE = join(import.meta.dirname, '../../../../.geo/regina/permits/permits.csv');
const ID = 'permits', DAYS = 14;
let cache: { at: number; rows: Record<string, string>[] } | undefined;
const money = (v: number) => (v >= 1e6 ? `$${(v / 1e6).toFixed(1)} million` : v >= 1e3 ? `$${Math.round(v / 1e3)},000` : `$${Math.round(v)}`);
const place = (s: string) => s.split(/,\s*REGINA\b/i)[0].toLowerCase().replace(/\b\w/g, (c) => c.toUpperCase());

export default defineAdapter({
  id: ID,
  intervalMs: 3600e3,
  staleAfterMs: 9 * 86400e3,
  async poll(ctx) {
    if (!existsSync(FILE)) throw new Error('permits not built yet');
    const m = statSync(FILE).mtimeMs;
    if (!cache || cache.at < m) cache = { at: m, rows: csv(readFileSync(FILE, 'utf8')) };
    const now = Date.now(), from = now - DAYS * 86400e3, out: CityEvent[] = [];
    for (const r of cache.rows) {
      const t = Date.parse(r.issued + 'T12:00:00-06:00'); if (!(t >= from) || !r.lat) continue;
      const v = +r.value || 0, units = +r.units || 0, lost = +r.units_lost || 0, work = r.work || r.type;
      const big = /new construction/i.test(work) || /demolition/i.test(r.type) || v >= 5e5;
      const what = /demolition/i.test(r.type) ? 'Demolition' : /new construction/i.test(work) ? `New ${r.use?.toLowerCase() || 'building'}` : r.type;
      const bits = [units ? `${units} new unit${units > 1 ? 's' : ''}` : '', lost ? `${lost} unit${lost > 1 ? 's' : ''} lost` : '', v ? money(v) : ''].filter(Boolean);
      out.push({
        id: `${ID}:${r.permit}`, kind: /new construction|demolition/i.test(work + r.type) ? 'development' : 'permit', source: ID,
        title: `${what}${bits.length ? ': ' + bits.join(', ') : ''}`, place: place(r.location), lat: +r.lat, lon: +r.lon, t,
        severity: big ? 1 : 0, basis: 'observed', expires: t + (DAYS + 1) * 86400e3,
        detail: `Building permit ${r.permit}, issued ${r.issued}${r.neighbourhood && r.neighbourhood !== 'UNDEVELOP' ? ' in ' + r.neighbourhood : ''}.${r.construction_type ? ' ' + r.construction_type.replace(/^\d+-/, '').split(';')[0] + '.' : ''}`,
        url: 'https://openregina.ca/dataset/building-permit-report',
        props: { permit: r.permit, use: r.use, work, value: v ? money(v) : undefined, units: units || undefined, storeys: +r.storeys || undefined, contractor: r.contact_type === 'Contractor' && r.name ? r.name : undefined },
      });
    }
    ctx.setEvents(out);
  },
});
