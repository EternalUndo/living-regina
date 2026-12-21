import { CITY, type City } from './city.ts';
/**
 * The normalized model shared by server and client.
 *
 *  Entity      a thing with a place: a train, a plane, a bike dock, a tide gauge, a stadium
 *  CityEvent   something with a time and (usually) a place: a delay, a 311 report, a concert
 *  EnvReading  a city-wide value that shapes the rendered world: weather, tide, sky
 *  Observation something the intelligence layer noticed about the above
 */

/** How we know something. Shown to the user; never blur these together. */
export type Basis =
  | 'observed'   // reported by a sensor, vehicle or authority
  | 'estimated'  // extrapolated from observations (e.g. last fix + schedule)
  | 'scheduled'  // published plan, not confirmed to be happening
  | 'historical' // a record of something that is over
  | 'simulated'; // representative only, no individual counterpart in reality

export type EntityKind =
  | 'subway' | 'lightrail' | 'commuter' | 'bus' | 'silverline' | 'ferry' | 'amtrak' | 'shuttle'
  | 'aircraft' | 'helicopter' | 'vessel'
  | 'station' | 'bikeshare' | 'camera' | 'parking' | 'ev' | 'bridge' | 'sign' | 'roadsegment'
  | 'sensor' | 'buoy' | 'gauge' | 'venue' | 'wildlife' | 'satellite' | 'radio' | 'art' | 'place' | 'congregation' | 'community' | 'other';

export const MOVING: ReadonlySet<EntityKind> = new Set<EntityKind>([
  'subway', 'lightrail', 'commuter', 'bus', 'silverline', 'ferry', 'amtrak', 'shuttle', 'aircraft', 'helicopter', 'vessel',
]);

export interface Entity {
  /** Globally unique and stable between polls: `${sourceId}:${nativeId}` */
  id: string;
  kind: EntityKind;
  source: string;
  label: string;
  lat: number;
  lon: number;
  /** metres above sea level */
  alt?: number;
  /** degrees clockwise from true north */
  heading?: number;
  /** metres per second */
  speed?: number;
  /** when the provider says this was true (epoch ms) */
  t: number;
  basis: Basis;
  /** drop this entity if not refreshed by then (epoch ms) */
  expires?: number;
  /** display-ready or renderer-relevant extras. Keep it small. */
  props: Record<string, unknown>;
}

export type EventKind =
  | 'transit-alert' | 'elevator-outage' | 'flight-delay' | 'flight' | 'marine' | 'port-call' | 'bridge'
  | 'traffic' | 'road-closure' | 'construction' | 'crash' | 'parking' | 'snow-emergency' | 'street-cleaning'
  | 'weather-alert' | 'emergency-alert' | 'flood' | 'lightning' | 'air-quality' | 'water-quality' | 'power-outage' | 'water-main'
  | 'crime-report' | 'fire-report' | '311' | 'permit' | 'development' | 'public-meeting' | 'public-works' | 'business'
  | 'sports' | 'concert' | 'theater' | 'festival' | 'market' | 'museum' | 'university' | 'lecture' | 'parade' | 'fireworks' | 'demonstration' | 'community' | 'film'
  | 'wildlife' | 'astronomy' | 'satellite-pass' | 'earthquake' | 'internet-outage' | 'launch' | 'news' | 'library' | 'skating' | 'recreation' | 'worship' | 'other';

export interface CityEvent {
  id: string;
  kind: EventKind;
  source: string;
  title: string;
  detail?: string;
  /** omitted when the event is area-wide */
  lat?: number;
  lon?: number;
  /** human place, e.g. "Fenway Park" or "Dorchester" */
  place?: string;
  /** published / reported time (epoch ms) */
  t: number;
  /** when it starts / ends in the real world (epoch ms) */
  start?: number;
  end?: number;
  /** 0 ambient · 1 notable · 2 significant · 3 urgent */
  severity: 0 | 1 | 2 | 3;
  basis: Basis;
  url?: string;
  expires?: number;
  props: Record<string, unknown>;
}

export interface EnvReading { key: string; value: unknown; t: number; source: string; basis: Basis }

export interface Observation {
  id: string;
  t: number;
  text: string;
  /** Is this a plain fact, two facts that coincide, or our guess at why? */
  certainty: 'observed' | 'correlation' | 'inferred';
  lat?: number;
  lon?: number;
  kind: string;
  /** 0..1 how interesting */
  weight: number;
  /** ids of entities/events this rests on */
  evidence: string[];
  sources: string[];
  expires?: number;
}

export type SourceClass = 'live' | 'near-real-time' | 'scheduled' | 'historical' | 'static' | 'simulated';
export type IntegrationStatus =
  | 'integrated'      // adapter exists, works with no credentials
  | 'needs-key'       // adapter exists, dormant until a credential is supplied
  | 'baked'           // consumed at build time by the geodata pipeline
  | 'verified'        // endpoint tested and working, not (yet) integrated
  | 'restricted'      // terms, auth or pricing prevent use
  | 'unavailable'     // tested and broken / does not exist
  | 'rejected';       // works, but not worth it or not appropriate

/** One record in the data source registry (registry/*.json). */
export interface SourceRecord {
  id: string;
  name: string;
  provider: string;
  category: string;
  docs: string | null;
  endpoint: string | null;
  dataType: string;
  coverage: string;
  auth: string;
  pricing: string;
  rateLimit: string;
  updateFrequency: string;
  /** what we measured, not what is advertised */
  observedLatency: string | null;
  license: string;
  class: SourceClass;
  status: IntegrationStatus;
  /** ISO date of the last manual test and what happened */
  tested: { at: string; result: string } | null;
  limitations: string;
  adapter?: string;
  activation?: string;
}

export interface SourceHealth {
  id: string;
  state: 'ok' | 'stale' | 'error' | 'dormant' | 'starting';
  lastAttempt?: number;
  lastSuccess?: number;
  /** newest provider timestamp seen */
  newestObservation?: number;
  latencyMs?: number;
  failures: number;
  error?: string;
  entities: number;
  events: number;
  intervalMs: number;
  missing?: string[];
}

/** Changed fields only; `id` always present. */
export type EntityPatch = Partial<Entity> & { id: string };

export interface Delta {
  now: number;
  up?: Entity[];
  patch?: EntityPatch[];
  del?: string[];
  ev?: CityEvent[];
  evDel?: string[];
  env?: EnvReading[];
  obs?: Observation[];
  obsDel?: string[];
  health?: SourceHealth[];
}

/** The city's extent: everything we ingest is clipped to this unless it is sky or sea context. */
export const BOUNDS: Readonly<City['bounds']> = CITY.bounds;
export const CENTER: Readonly<City['center']> = CITY.center;
export const inBounds = (lat: number, lon: number, pad = 0) =>
  lat >= BOUNDS.south - pad && lat <= BOUNDS.north + pad && lon >= BOUNDS.west - pad && lon <= BOUNDS.east + pad;
