import { createHash, randomBytes } from 'node:crypto';
import type { CityEvent } from '../../../../shared/model.ts';
import { defineAdapter, distM, FT, HttpError, MPS_PER_KNOT, ts, type AdapterContext } from '../../core/adapter.ts';
import { inBounds, type Entity } from '../../../../shared/model.ts';
import { AIRLINE, CARRIERS, isHeli, privateId, withhold, type Ac } from './_privacy.ts';
import { airlineName, route, warm } from './_routes.ts';
import { AIRPORT, classify, RunwayLog } from './_runways.ts';
import { CITY } from '../../../../shared/city.ts';

/** Where to ask around: the city's own choice, or 40 nautical miles about its centre. */
const AT = CITY.air ?? { lat: +CITY.center.lat.toFixed(2), lon: +CITY.center.lon.toFixed(2), nm: 40 }, HUB = AIRPORT ?? CITY.center;
const FI = `https://opendata.adsb.fi/api/v3/lat/${AT.lat}/lon/${AT.lon}/dist/${AT.nm}`, LOL = `https://api.adsb.lol/v2/point/${AT.lat}/${AT.lon}/${AT.nm}`;
/** adsb.lol allows 500 requests a day without a key (1,000 with a free one). */
const LOL_EVERY = { keyless: 175e3, keyed: 90e3 };
/** GPS height minus sea-level height here (geoid undulation, metres). Left out of city.json, heights can be a few tens of metres off. */
const GEOID = AIRPORT?.geoidM ?? 0;

const st = { fiAfter: 0, fiFails: 0, lolAfter: 0, lolAt: 0, fiError: undefined as unknown };
const log = new RunwayLog();
/** hex → last time adsb.fi (which carries owners and privacy flags) showed it may be published */
const cleared = new Map<string, number>();
/** an anonymous light aircraft's id: salted and changed every day, so it cannot be followed from one day to the next */
const daySalt = randomBytes(16);
const dailyId = (hex: string) => 'ga' + createHash('sha256').update(daySalt).update(new Date().toISOString().slice(0, 10)).update(hex).digest('hex').slice(0, 10);
const typeTitle = (s: string) => s.replace(/(?<![\w-])([A-Z])([A-Z]{2,})(?![\w-])/g, (_, a, b) => a + b.toLowerCase()).replace(/\b(Airbus A)-(\d)/, '$1$2');

async function snapshot(ctx: AdapterContext): Promise<{ list: Ac[]; now: number; via: 'adsb.fi' | 'adsb.lol' } | undefined> {
  const prefer = ctx.secret('AIRCRAFT_PROVIDER'), t = Date.now();
  if (prefer !== 'adsb.lol' && t >= st.fiAfter) {
    try {
      const d = await ctx.json<any>(FI, { timeoutMs: 8000 });
      st.fiFails = 0; st.fiError = undefined;
      return { list: d.aircraft ?? d.ac ?? [], now: ts(d.now) ?? t, via: 'adsb.fi' };
    } catch (e) {
      // errors count toward adsb.fi's limit, so step back well below one request a second
      st.fiError = e; st.fiFails++;
      st.fiAfter = t + Math.max(e instanceof HttpError ? e.retryAfterMs ?? 0 : 0, Math.min(20e3 * 2 ** st.fiFails, 600e3));
    }
  }
  if (t >= st.lolAfter) {
    const key = ctx.secret('ADSB_LOL_API_KEY');
    st.lolAfter = t + (key ? LOL_EVERY.keyed : LOL_EVERY.keyless);
    const d = await ctx.json<any>(LOL, { timeoutMs: 25e3, headers: key ? { 'x-api-key': key } : {} });
    st.lolAt = Date.now();
    return { list: d.ac ?? d.aircraft ?? [], now: ts(d.now) ?? t, via: 'adsb.lol' };
  }
  // Between budgeted fallback polls there is nothing new to say; past that, admit the outage.
  if (t - st.lolAt < 200e3) return undefined;
  throw st.fiError ?? new Error('no aircraft provider available');
}

/** Aircraft around the city from community ADS-B receivers: adsb.fi, falling back to adsb.lol. */
export default defineAdapter({
  id: 'aircraft',
  intervalMs: 5000,
  staleAfterMs: 60e3,
  optional: ['AIRCRAFT_PROVIDER', 'ADSB_LOL_API_KEY'],
  async poll(ctx) {
    const snap = await snapshot(ctx); if (!snap) return;
    const { list, now, via } = snap, t0 = Date.now();
    for (const [h, t] of cleared) if (t0 - t > 24 * 3600e3) cleared.delete(h);
    // regional pressure setting, from what crews have dialled in, turns pressure altitude into height near the ground
    const qnhs = list.map((a) => a.nav_qnh).filter((q): q is number => !!q && q > 940 && q < 1060 && Math.abs(q - 1013.25) > 0.3).sort((a, b) => a - b);
    const qnh = qnhs.length >= 5 ? qnhs[qnhs.length >> 1] : 1013.25;
    const out: Entity[] = [], calls: string[] = [], moves: { a: { hex: string }; rw: { op: 'arr' | 'dep'; rwy: string }; airline: string; t: number }[] = []; let withheld = 0;
    for (const a of list) {
      if (a.lat == null || a.lon == null) continue;
      const ground = a.alt_baro === 'ground', age = a.seen_pos ?? 0;
      if (age > (ground ? 120 : 60)) continue;
      // A city may show light aircraft anonymously (city.json air.ga 'anonymous'): only Canadian-registered (ICAO block C00000-C3FFFF,
      // where no owner opt-out list applies), fixed-wing and not withheld for any other reason. They lose every identifier below.
      const anonGA = CITY.air?.ga === 'anonymous' && /^c[0-3]/i.test(a.hex) && !isHeli(a) && !AIRLINE.test(a.flight?.trim() ?? '') && !withhold(a);
      if (!anonGA && (via === 'adsb.lol' ? withhold(a) || !(cleared.has(a.hex) || CARRIERS.has(a.flight?.slice(0, 3) ?? '') && AIRLINE.test(a.flight?.trim() ?? '')) : withhold(a))) { withheld++; cleared.delete(a.hex); continue; }
      if (via === 'adsb.fi') cleared.set(a.hex, t0);
      const t = now - age * 1000, call = a.flight?.trim() || undefined, airline = call && AIRLINE.test(call) ? call : undefined;
      const alt = ground ? (AIRPORT && distM(a.lat, a.lon, AIRPORT.lat, AIRPORT.lon) < 4000 ? AIRPORT.groundM ?? 0 : undefined)
        : a.alt_geom != null ? Math.max(0, a.alt_geom * FT - GEOID)
        : typeof a.alt_baro === 'number' ? Math.max(0, a.alt_baro * FT + (qnh - 1013.25) * 8.23) : undefined;
      const vr = (a.geom_rate ?? a.baro_rate) != null ? (a.geom_rate ?? a.baro_rate)! * FT / 60 : undefined;
      const gs = a.gs != null ? a.gs * MPS_PER_KNOT : undefined, heading = a.track ?? a.true_heading;
      let rw: { op: 'arr' | 'dep'; rwy: string } | undefined;
      const heli = isHeli(a);
      if (AIRPORT && !ground && !heli && alt != null && gs != null && a.track != null && vr != null && distM(a.lat, a.lon, AIRPORT.lat, AIRPORT.lon) < 20e3) {
        rw = classify({ lat: a.lat, lon: a.lon, alt, track: a.track, gs, vr });
        if (rw && airline && log.add(a.hex, rw.op, rw.rwy, t)) moves.push({ a, rw, airline, t });
      }
      if (airline) calls.push(airline);
      const leg = airline ? route(airline, a.lat, a.lon, rw?.op) : undefined, name = airline && airlineName(airline);
      const typeName = a.desc ? typeTitle(a.desc) : undefined;
      out.push({
        id: 'aircraft:' + (airline ? a.hex : anonGA ? dailyId(a.hex) : privateId(a.hex)), kind: heli ? 'helicopter' : 'aircraft', source: 'aircraft', basis: 'observed',
        // a registration used as a callsign identifies its owner, so private aircraft are described by type only
        label: airline ? (name ? `${name} ${AIRLINE.exec(airline)![2]}` : airline) : anonGA ? (typeName ? `Light aircraft (${typeName})` : 'Light aircraft') : typeName ?? a.t ?? (heli ? 'Helicopter' : 'Private aircraft'),
        lat: a.lat, lon: a.lon, alt: alt == null ? undefined : Math.round(alt), heading: heading ?? undefined, speed: gs == null ? undefined : +gs.toFixed(1), t,
        expires: t0 + (via === 'adsb.fi' ? 60e3 : 200e3),
        props: {
          callsign: airline, type: a.t, typeName, category: a.category, onGround: ground || undefined, vr: vr == null ? undefined : +vr.toFixed(1),
          squawk: anonGA ? undefined : a.squawk, airline: name, from: leg?.from, to: leg?.to, routeBasis: leg ? 'scheduled' : undefined, anonymous: anonGA || undefined,
          runway: rw?.rwy, phase: rw ? (rw.op === 'arr' ? `Landing runway ${rw.rwy}` : `Departing runway ${rw.rwy}`) : undefined, via,
        },
      });
    }
    ctx.setEntities(out);
    // each confirmed takeoff and landing at the city's airport, for City activity: airline flights only, never private aircraft
    if (AIRPORT && moves.length) {
      const ev: CityEvent[] = [];
      for (const m of moves) {
        const e = out.find((x) => x.id === 'aircraft:' + m.a.hex); if (!e) continue;
        const dep = m.rw.op === 'dep', other = dep ? e.props.to : e.props.from;
        ev.push({
          id: `flight:${m.a.hex}:${m.rw.op}:${Math.floor(m.t / 3600e3)}`, kind: 'flight', source: 'aircraft', basis: 'observed', severity: 1,
          title: `${dep ? 'Departed' : 'Landing'}: ${e.label}${other ? (dep ? ' to ' : ' from ') + other : ''}`,
          detail: `${dep ? 'Climbing out from' : 'On final approach to'} runway ${m.rw.rwy} at ${AIRPORT.name ?? AIRPORT.iata}${e.props.typeName ? ` · ${e.props.typeName}` : ''}${other && e.props.routeBasis === 'scheduled' ? ' · route from the published schedule' : ''}.`,
          lat: AIRPORT.lat, lon: AIRPORT.lon, place: `${AIRPORT.name ?? ''} Airport (${AIRPORT.iata})`.trim(), t: m.t, expires: m.t + 3 * 3600e3,
          props: { callsign: m.airline, runway: m.rw.rwy, op: m.rw.op, entity: e.id },
        });
      }
      if (ev.length) ctx.upsertEvents(ev);
    }
    const low = out.filter((e) => inBounds(e.lat, e.lon, 0.2) && (e.alt ?? 0) < 3000).sort((x, y) => distM(x.lat, x.lon, HUB.lat, HUB.lon) - distM(y.lat, y.lon, HUB.lat, HUB.lon));
    warm(ctx, [...low.map((e) => e.props.callsign as string | undefined).filter((c): c is string => !!c), ...calls]);
    const s = log.summary();
    if (s.last) ctx.env('runways', { airport: AIRPORT?.iata, ...s, last: undefined }, s.last, 'estimated');
  },
});
