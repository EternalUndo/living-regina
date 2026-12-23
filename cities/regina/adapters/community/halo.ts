import { existsSync, readFileSync, statSync } from 'node:fs';
import { join } from 'node:path';
import { csv, defineAdapter } from '../../../../server/src/core/adapter.ts';
import type { CityEvent, Entity, EventKind } from '../../../../shared/model.ts';
import { opaque } from '../../privacy.ts';

/**
 * The community halo: where people are gathered for community life right now, and how much it lifts the area around.
 *
 * Emitters (made by the bake-side scripts in cities/regina/halo and cities/regina/events, refreshed nightly):
 *  - organizations: CRA registered charities placed at the building where they gather (.geo/regina/halo/congregations.csv),
 *    weighted by the owner's rules (rules.json: faith 3.32 after the Halo Project's urban median, schools and secular 1)
 *    and sized by spending (excluding gifts to other charities) at an assumed $ per regular participant;
 *  - library branches (.geo/regina/halo/libraries.json): their own weekly hours, people from the library's published visits;
 *  - private amenities (.geo/regina/halo/amenities.json, OpenStreetMap): bars, restaurants, cafés, shops while open, weight 1;
 *  - public events (.geo/regina/events/events.jsonl), weight 1, sized by an assumed turnout for their kind;
 *  - sports facilities (.geo/regina/events/sports_facilities.json): fields, courts, rinks, hills, arenas, in season only, weight 1,
 *    sized by an assumed number of users by kind (rules.json "sports").
 * When an organization is gathered is estimated from typical hours for its tradition (services) or office hours; events
 * use their published times. The sum, never capped, is sent as env 'halo' for the ground glow; places are entities
 * ('congregation' / 'community') and events that are on, or start within 3 hours, are City activity.
 * Groups that meet in a home have no pin, and their glow is centred away from the house (see halo/places.py).
 */
const ROOT = join(import.meta.dirname, '../../../..');
const ORGS = join(ROOT, '.geo/regina/halo/congregations.csv');
const EVENTS = join(ROOT, '.geo/regina/events/events.jsonl');
const RULES = join(ROOT, 'cities/regina/halo/rules.json');
const LIBS = join(ROOT, '.geo/regina/halo/libraries.json');
const AMEN = join(ROOT, '.geo/regina/halo/amenities.json');
const SPORTS = join(ROOT, '.geo/regina/events/sports_facilities.json'), REC = join(ROOT, '.geo/regina/halo/recreation.json');
const SCHED = join(ROOT, '.geo/regina/halo/schedules/weekly.csv'), SEVENTS = join(ROOT, '.geo/regina/halo/schedules/events.jsonl');
const ID = 'halo';

type Rules = { sentiment?: Record<string, unknown>; assumptions?: { dollarsPerParticipant?: number; standing?: number; gathered?: number; turnout?: Record<string, number> }; service?: { peoplePerStaff?: number; parttimeFactor?: number; noStaffCap?: number } };
type Org = { bn: string; name: string; w: number; basis: string; spend: number; lat: number; lon: number; pin: boolean; trad: string; method: string; category: string; url: string; type: string; hours: string; ft: number; pt: number };
type Ev = { id: string; source: string; title: string; category: string; start: string; end?: string; venue_name?: string; lat?: number; lon?: number; url?: string; cost?: string | null };

const TZ = 'America/Regina';
function local(t: number) {
  const p = Object.fromEntries(new Intl.DateTimeFormat('en-CA', { timeZone: TZ, weekday: 'short', hour: 'numeric', minute: 'numeric', hourCycle: 'h23' }).formatToParts(new Date(t)).map((x) => [x.type, x.value]));
  return { dow: ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'].indexOf(p.weekday), h: +p.hour + +p.minute / 60 };
}
/** Typical gathering hours by tradition: [day of week, from, to] in local hours. Estimates, labelled as such. */
const HOURS: Record<string, [number, number, number][]> = {
  christian: [[0, 9, 12.5]], catholic: [[6, 16.5, 18], [0, 8.5, 12.5]], orthodox: [[0, 9, 12.5]], adventist: [[6, 9.5, 12.5]],
  jewish: [[5, 18, 20], [6, 9.5, 12.5]], muslim: [[5, 12.5, 14.5]], sikh: [[0, 10, 13.5]], hindu: [[0, 10.5, 12.5]], buddhist: [[0, 9, 12]],
  jw: [[0, 10, 12], [3, 19, 21]], office: [[1, 8.5, 16.5], [2, 8.5, 16.5], [3, 8.5, 16.5], [4, 8.5, 16.5], [5, 8.5, 16.5]],
};
function tradition(r: Record<string, string>) {
  const s = `${r.category} ${r.denomination_hint} ${r.name}`.toLowerCase();
  if (r.halo_basis === 'school' || r.halo_basis === 'secular' || r.religious === 'N') return 'office';
  if (/jehovah/.test(s)) return 'jw';
  if (/catholic|parish|cathedral/.test(s) && !/ukrainian|anglican/.test(s)) return 'catholic';
  if (/orthodox/.test(s)) return 'orthodox';
  if (/adventist/.test(s)) return 'adventist';
  if (/islam|muslim|mosque|masjid/.test(s)) return 'muslim';
  if (/juda|jewish|synagogue|chabad/.test(s)) return 'jewish';
  if (/sikh|gurdwara/.test(s)) return 'sikh';
  if (/hindu|temple|vedic|samaj/.test(s)) return 'hindu';
  if (/buddh|vihara|dhamma/.test(s)) return 'buddhist';
  return 'christian';
}
const KIND: Record<string, EventKind> = { library: 'library', skating: 'skating', sport: 'sports', music: 'concert', arts: 'museum', family: 'recreation', education: 'lecture', festival: 'festival', market: 'market', community: 'community', worship: 'worship', other: 'community' };
const title = (s: string) => s.toLowerCase().replace(/\b(inc|corp|ltd)\.?\s*$/i, '').replace(/(^|[\s(/-])([a-z])/g, (_, a, b) => a + b.toUpperCase()).replace(/\s+/g, ' ').trim();

type Lib = { slug: string; name: string; url: string; address: string; hours: [number, number, number][]; weekly_hours: number; lat: number | null; lon: number | null; visits_year: number; people_open: number; visits_basis: string };
type Amen = { id: string; name: string; category: string; lon: number; lat: number; hours: [number, number, number][]; hours_basis: string; people_present_when_open: number; in_mall?: boolean };
type Slot = [number, number, number, string];
type Sport = { id: string; name: string; kind: string; lon: number; lat: number; season: string; open?: boolean };
let cache: { at: number; orgs: Org[]; events: Ev[]; rules: Rules; libs: Lib[]; amen: Amen[]; slots: Map<string, Slot[]>; sevents: (Ev & { bn?: string })[]; sports: Sport[] } | undefined;
function load() {
  const m = Math.max(...[ORGS, EVENTS, RULES, LIBS, AMEN, SCHED, SEVENTS, SPORTS, REC].map((p) => (existsSync(p) ? statSync(p).mtimeMs : 0)));
  if (cache && cache.at >= m) return cache;
  const rules: Rules = existsSync(RULES) ? JSON.parse(readFileSync(RULES, 'utf8')) : {};
  const orgs: Org[] = [];
  if (existsSync(ORGS)) for (const r of csv(readFileSync(ORGS, 'utf8'))) {
    const lat = +r.lat, lon = +r.lon; if (!r.lat || !Number.isFinite(lat) || r.held) continue;
    if (/^mailing/.test(r.place_method)) continue;   // only a mailing address, which can be someone's home
    orgs.push({ bn: r.bn, name: title(r.name), w: +r.halo_weight || 1, basis: r.halo_basis, spend: Math.max(0, +r.size_spend || 0), lat, lon,
      pin: !/halo-only/.test(r.place_method), trad: r.org_type === 'service' ? (r.service_hours === 'always' ? 'always' : 'office') : tradition(r), method: r.place_method, category: r.category, url: r.source_url,
      type: r.org_type || 'congregation', hours: r.service_hours, ft: +r.staff_ft || 0, pt: +r.staff_pt || 0 });
  }
  const events: Ev[] = existsSync(EVENTS) ? readFileSync(EVENTS, 'utf8').split('\n').filter(Boolean).map((l) => JSON.parse(l)) : [];
  const libs: Lib[] = existsSync(LIBS) ? JSON.parse(readFileSync(LIBS, 'utf8')).branches : [];
  const aj = existsSync(AMEN) ? JSON.parse(readFileSync(AMEN, 'utf8')) : null; const amen: Amen[] = aj ? (aj.amenities ?? aj.items ?? aj.features ?? (Array.isArray(aj) ? aj : [])) : [];
  const hm = (x: string) => { const [a, b] = (x || '').split(':').map(Number); return a + (b || 0) / 60; };
  const slots = new Map<string, Slot[]>();
  if (existsSync(SCHED)) for (const r of csv(readFileSync(SCHED, 'utf8'))) {
    if (!r.bn || r.day === '' || !r.start) continue;
    const e = r.end ? hm(r.end) : hm(r.start) + 1.5; (slots.get(r.bn) ?? slots.set(r.bn, []).get(r.bn)!).push([+r.day, hm(r.start), e > hm(r.start) ? e : e + 24, r.kind || 'worship']);
  }
  const sevents = existsSync(SEVENTS) ? readFileSync(SEVENTS, 'utf8').split('\n').filter(Boolean).map((l) => JSON.parse(l)) : [];
  const sports: Sport[] = existsSync(SPORTS) ? JSON.parse(readFileSync(SPORTS, 'utf8')).facilities : [];
  // an outdoor rink is open only when the City's rink status says so (recreation.py); match each rink by position
  const rinks: { lon: number; lat: number; status?: string }[] = existsSync(REC) ? JSON.parse(readFileSync(REC, 'utf8')).rinks ?? [] : [];
  for (const f of sports) if (/rink|oval/.test(f.kind)) { const near = rinks.filter((k) => Math.hypot((k.lon - f.lon) * 64e3, (k.lat - f.lat) * 111e3) < 120); f.open = near.some((k) => /^open/i.test(String(k.status ?? ''))); }
  cache = { at: m, orgs, events, rules, libs, amen, slots, sevents, sports };
  return cache;
}

export default defineAdapter({
  id: ID,
  intervalMs: 5 * 60e3,
  staleAfterMs: 3 * 86400e3,
  async poll(ctx) {
    const { orgs, events, rules, libs, amen, slots, sevents, sports } = load(); if (!orgs.length && !events.length) throw new Error('no halo inputs yet');
    const a = rules.assumptions ?? {}, perHead = a.dollarsPerParticipant ?? 1200, standing = a.standing ?? 0.05, gathered = a.gathered ?? 0.6;
    const turnout = a.turnout ?? { library: 15, skating: 30, sport: 250, music: 200, arts: 60, family: 40, education: 40, festival: 400, market: 300, community: 40, worship: 80, other: 30 };
    const now = Date.now(), { dow, h } = local(now);
    const pts: [number, number, number][] = [], ents: Entity[] = [], evs: CityEvent[] = [];
    const sv = rules.service ?? {}, perStaff = sv.peoplePerStaff ?? 4, ptf = sv.parttimeFactor ?? 0.5, cap = sv.noStaffCap ?? 50;
    for (const o of orgs) {
      // congregations: spending at an assumed $ per regular participant; service organizations: staff reported to CRA x people served per staff
      const staff = o.ft + ptf * o.pt, svc = o.type === 'service';
      const people = svc ? (staff > 0 ? staff * perStaff : Math.min(cap, o.spend / perHead)) : o.spend / perHead;
      // published service times where we have them (cities/regina/halo/schedules.py), else typical hours for the tradition
      const mine = slots.get(o.bn), slot = mine?.find(([d, f, t]) => d === dow && h >= f && h < t);
      const on = mine ? !!slot : o.trad === 'always' || (HOURS[o.trad] ?? []).some(([d, f, t]) => d === dow && h >= f && h < t);
      // a weekend main service gathers most of a congregation; a weekday Mass, study, youth group or meal a fraction of it
      const share = slot ? (slot[3] === 'worship' ? (slot[0] === 0 || slot[0] === 6 ? gathered : 0.15) : 0.2) : gathered;
      const s = o.w * people * (on ? (svc ? 1 : share) : standing);
      if (s > 0) pts.push([+o.lat.toFixed(5), +o.lon.toFixed(5), +s.toFixed(1)]);
      if (!o.pin) continue;
      ents.push({
        id: `${ID}:${opaque(o.bn)}`, kind: o.basis === 'faith' ? 'congregation' : 'community', source: ID, basis: 'estimated', label: o.name, lat: o.lat, lon: o.lon, t: now, expires: now + 15 * 60e3,
        props: { status: svc ? (on ? (o.trad === 'always' ? 'Open around the clock' : 'Open now (weekday hours)') : 'Closed now (weekday hours)') : on ? (mine ? `Gathered now (${slot?.[3] === 'worship' ? 'service' : slot?.[3]}, published times)` : 'Gathered now (typical hours)') : mine ? 'Between gatherings (published times)' : 'Between gatherings', weight: `×${o.w}`,
          times: mine ? mine.map(([d, f]) => `${['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'][d]} ${Math.floor(f)}:${String(Math.round((f % 1) * 60)).padStart(2, '0')}`).slice(0, 8).join(', ') : undefined,
          size: svc ? (staff > 0 ? `about ${Math.round(people)} people served while open (${o.ft + o.pt < 5 ? 'fewer than 5 staff' : `${o.ft} full-time and ${o.pt} part-time staff`}, CRA)` : `about ${Math.round(people)} people (from spending; no staff reported, capped at ${cap})`) : `about ${Math.round(people)} regular participants (from spending)`, spending: o.spend >= 1e5 ? `about $${(Math.round(o.spend / 1e5) * 1e5).toLocaleString('en-CA')} a year (CRA)` : 'under $100,000 a year (CRA)', category: o.category, placed: o.method.replace(/^web-/, 'found: ').replace(/_/g, ' '), url: o.url || undefined },
      });
    }
    // library branches: their own weekly hours; people inside while open from the library's published visits
    const fmt = (x: number) => `${Math.floor(x) % 12 || 12}:${String(Math.round((x % 1) * 60)).padStart(2, '0')}${x >= 12 ? 'pm' : 'am'}`;
    for (const b of libs) {
      if (b.lat == null || b.lon == null) continue;
      const open = b.hours.find(([d, f, t]) => d === dow && h >= f && h < t), s = open ? b.people_open : 0;
      if (s > 0) pts.push([b.lat, b.lon, s]);
      ents.push({ id: `${ID}:rpl-${b.slug}`, kind: 'community', source: ID, basis: 'estimated', label: b.name, lat: b.lat, lon: b.lon, t: now, expires: now + 15 * 60e3,
        props: { status: open ? `Open now, until ${fmt(open[2])}` : 'Closed now', weight: '×1', size: `about ${Math.round(b.people_open)} people inside while open`, visits: `about ${b.visits_year.toLocaleString('en-CA')} a year (${b.visits_basis})`,
          hours: `${b.weekly_hours} hours a week`, address: b.address, url: b.url } });
    }
    // private amenities (OSM, ODbL): bars, restaurants, cafés, shops... glow with the people likely inside while open.
    // A shop inside a mall is already counted in the mall's figure. Not pinned: there are too many, and they are not the halo's subject.
    for (const a of amen) {
      if (a.in_mall || a.lat == null) continue;
      const hrs = a.hours ?? [], open = hrs.some(([d, f, t]) => (d === dow && h >= f && h < t) || (d === (dow + 6) % 7 && t > 24 && h < t - 24));
      if (open && a.people_present_when_open > 0) pts.push([+a.lat.toFixed(5), +a.lon.toFixed(5), a.people_present_when_open]);
    }
    // sports facilities, in season: an assumed number of users by kind at busy hours, a quarter of it at other open hours
    const sp: any = (rules as any).sports ?? {}, ppl: Record<string, number> = sp.people ?? {}, wx: any = ctx.getEnv('weather')?.value ?? {};
    const month = +new Intl.DateTimeFormat('en-CA', { timeZone: TZ, month: 'numeric' }).format(now), inM = ([a, b]: number[]) => (a <= b ? month >= a && month <= b : month >= a || month <= b);
    const wkend = dow === 0 || dow === 6, raining = (wx.precipMmH ?? 0) > 0.3 && (wx.tempC ?? 0) > 1;
    const busy = (o: number, c: number) => (h < o || h >= c ? 0 : wkend ? (h >= 9 && h < 19 ? 1 : 0.25) : h >= 17 && h < 21 ? 1 : 0.25);
    for (const f of sports) {
      const n = ppl[f.kind] ?? 0; if (!n || f.lat == null) continue;
      let k = 0;
      if (f.season === 'summer') k = inM(f.kind === 'golf_course' ? sp.summer?.golfMonths ?? [4, 10] : sp.summer?.months ?? [5, 9]) && (wx.tempC ?? 15) >= (sp.summer?.minTempC ?? 5) && !raining ? busy(9, 22) : 0;
      else if (f.season === 'winter' && /rink|oval/.test(f.kind)) k = f.open ? busy(10, 21) : 0;
      else if (f.season === 'winter') k = inM(sp.winter?.months ?? [12, 3]) && (wx.snowDepthM ?? 0) >= (sp.winter?.minSnowM ?? 0.05) ? busy(10, 21) : 0;
      else k = busy(6, 22);
      if (k > 0) pts.push([+f.lat.toFixed(5), +f.lon.toFixed(5), +(n * k).toFixed(1)]);
    }
    const where = new Map(orgs.map((o) => [o.bn, o]));
    for (const e of sevents) {                                              // dated congregational events, at the church
      const o = e.bn ? where.get(e.bn) : undefined; if (!o || !o.pin) continue;
      const s0 = Date.parse(e.start), e0 = e.end ? Date.parse(e.end) : s0 + 1.5 * 3600e3; if (!Number.isFinite(s0) || e0 - s0 > 12 * 3600e3) continue;
      const live = s0 <= now && now < e0, soon = s0 > now && s0 - now < 3 * 3600e3;
      if (live) pts.push([o.lat, o.lon, o.w * (turnout.worship ?? 80)]);
      if (live || soon) evs.push({ id: `${ID}:sched:${opaque(String(e.id))}`, kind: 'worship', source: ID, title: e.title, place: o.name, lat: o.lat, lon: o.lon, t: now, start: s0, end: e0, severity: 1, basis: 'scheduled', url: (e as any).source_url, expires: e0, props: {} });
    }
    for (const e of events) {
      const s0 = Date.parse(e.start), e0 = e.end ? Date.parse(e.end) : s0 + 2 * 3600e3;
      if (!Number.isFinite(s0) || e0 - s0 > 12 * 3600e3) continue;               // an exhibition running for weeks is not a gathering
      const live = s0 <= now && now < e0, soon = s0 > now && s0 - now < 3 * 3600e3;
      if (live && e.lat != null && e.lon != null) pts.push([+e.lat.toFixed(5), +e.lon.toFixed(5), +(1 * (turnout[e.category] ?? 30)).toFixed(1)]);
      if ((live || soon) && e.lat != null && e.lon != null)
        evs.push({ id: `${ID}:${e.id}`, kind: KIND[e.category] ?? 'community', source: ID, title: e.title, place: e.venue_name || undefined, lat: e.lat, lon: e.lon, t: now, start: s0, end: e0,
          severity: 1, basis: 'scheduled', url: e.url, expires: e0, props: { from: e.source, cost: e.cost ?? undefined } });
    }
    ctx.setEntities(ents); ctx.setEvents(evs);
    ctx.env('halo', { points: pts, unit: 'weighted people', note: 'estimated: spending-based size, typical hours, assumed turnout', sentiment: (rules as any).sentiment }, now, 'estimated');
  },
});
