import { defineAdapter } from '../../../../server/src/core/adapter.ts';
import { readings } from '../../../../server/src/adapters/env/_readings.ts';

/**
 * Ice on Wascana Lake and the creeks, estimated from Environment Canada's observed daily mean temperatures at Regina
 * International (climate station 4016566; Regina RCS 4016699 when a day is missing there). Nobody publishes ice cover for
 * Wascana, so this is a freezing-degree-day estimate, and says so (basis 'estimated').
 *
 * Running sum S = max(0, S - Tmean) over the cold season: every day below 0 °C adds to it, every day above takes away.
 * A shallow, sheltered lake like Wascana (about 1.5 to 2 m) skims over after some 15 °C·days and holds full ice by about 45;
 * spring thaw days draw the same store down until it opens. Sets env('ice', { cover 0..1 }) for the renderer.
 */
const BASE = 'https://api.weather.gc.ca/collections/climate-daily/items';
const STATIONS = ['4016566', '4016699'];
const LAKE = { lat: 50.4372, lon: -104.6122 };
const SKIM = 15, FULL = 45;
const ID = 'lake-ice';

type Day = { properties: { LOCAL_DATE: string; MEAN_TEMPERATURE: number | null } };

export default defineAdapter({
  id: ID,
  intervalMs: 3 * 3600e3,
  staleAfterMs: 2 * 86400e3,
  async poll(ctx) {
    const to = new Date(), from = new Date(to.getTime() - 200 * 86400e3), iso = (d: Date) => d.toISOString().slice(0, 10);
    const byDate = new Map<string, number>();
    for (const st of STATIONS) {
      const d = await ctx.json<{ features?: Day[] }>(`${BASE}?CLIMATE_IDENTIFIER=${st}&datetime=${iso(from)}/${iso(to)}&sortby=LOCAL_DATE&limit=400&f=json&properties=LOCAL_DATE,MEAN_TEMPERATURE`, { timeoutMs: 30e3 }).catch(() => undefined);
      for (const f of d?.features ?? []) { const k = f.properties.LOCAL_DATE?.slice(0, 10), v = f.properties.MEAN_TEMPERATURE; if (k && v != null && !byDate.has(k)) byDate.set(k, v); }
    }
    const days = [...byDate.entries()].sort((a, b) => a[0].localeCompare(b[0]));
    if (days.length < 30) throw new Error(`only ${days.length} days of temperatures`);
    let S = 0, cold = 0;
    for (const [, t] of days) { S = Math.max(0, S - t); if (t < 0) cold++; }
    const lastDay = days.at(-1)![0], t = Date.parse(lastDay + 'T23:59:00-06:00');
    const sm = (a: number, b: number, x: number) => { const u = Math.min(1, Math.max(0, (x - a) / (b - a))); return u * u * (3 - 2 * u); };
    const cover = +sm(SKIM * 0.4, FULL, S).toFixed(2);
    const status = cover >= 0.98 ? 'frozen over' : cover > 0.05 ? 'freezing (partial ice)' : S > 0 ? 'cold, open water' : 'open water';
    ctx.env('ice', { cover, freezingDegreeDays: Math.round(S), through: lastDay, station: 'ECCC 4016566 Regina Intl' }, t, 'estimated');
    ctx.setEntities([{
      id: `${ID}:wascana`, kind: 'gauge', source: ID, basis: 'estimated', label: 'Wascana Lake ice', ...LAKE, t,
      props: {
        status, url: 'https://climate.weather.gc.ca/',
        readings: readings([['Ice cover (estimated)', cover * 100, '%'], ['Freezing degree-days', S, '°C·days'], ['Last day counted', days.at(-1)![1], '°C mean']]),
      },
    }]);
  },
});
