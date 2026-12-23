import type { SourceHealth } from '../../../shared/model.ts';
import { HttpError, type Adapter, type AdapterContext } from './adapter.ts';
import type { Db } from './db.ts';
import { Http } from './http.ts';
import type { Store } from './store.ts';
/** Where each source's last good result is kept. Raise the number when a source starts publishing less (privacy), so old copies are never served again. */
const STATE = 'state:2:';

/**
 * A copy that owns its strings. A title cut out of a downloaded feed can share the whole download's memory, so what a
 * slow source hands over (and what is kept of it for the next start) would hold every byte of its last answer: 11 MB
 * for one library calendar. The copy goes through JSON, the form these values are stored and sent in anyway.
 */
const own = <T>(v: T): T => JSON.parse(JSON.stringify(v));

/** Owns the life of one adapter: schedule, backoff, health. Nothing here may throw outward. */
export class Runner {
  private abort = new AbortController();
  private timer?: NodeJS.Timeout;
  private http: Http;
  health: SourceHealth;
  ctx: AdapterContext;
  /** last good output of slow sources, so a restart neither blanks the city nor re-polls everyone */
  private keep: { at: number; newest?: number; ent: Record<string, any[]>; ev: Record<string, any[]>; env: Record<string, any> } = { at: 0, ent: {}, ev: {}, env: {} };
  private get slow() { return !!this.adapter.poll && this.adapter.intervalMs >= 5 * 60e3; }

  constructor(public adapter: Adapter, private store: Store, private db: Db | null, private env = process.env) {
    const a = adapter, id = a.id;
    this.http = new Http(this.abort.signal);
    this.health = { id, state: 'starting', failures: 0, entities: 0, events: 0, intervalMs: a.intervalMs };
    const allowed = new Set([...(a.requires ?? []), ...(a.optional ?? [])]);
    const note = (t?: number) => { if (t && t <= Date.now() + 60e3 && t > (this.health.newestObservation ?? 0)) this.health.newestObservation = t; };
    this.ctx = {
      json: (u, o) => this.http.json(u, o), text: (u, o) => this.http.text(u, o), buffer: (u, o) => this.http.buffer(u, o),
      setEntities: (l, s = '') => { l.forEach((e) => note(e.t)); if (this.slow) this.keep.ent[s] = l = own(l); store.setEntities(id, s, l); },
      upsertEntities: (l) => { for (const e of l) { note(e.t); store.putEntity(e); } },
      setEvents: (l, s = '') => { l.forEach((e) => note(e.t)); if (this.slow) this.keep.ev[s] = l = own(l); store.setEvents(id, s, l); },
      upsertEvents: (l) => { for (const e of l) { note(e.t); store.putEvent(e); } },
      env: (key, value, t = Date.now(), basis = 'observed') => { note(t); let r = { key, value, t, source: id, basis }; if (this.slow) this.keep.env[key] = r = own(r); store.setEnv(r); },
      getEnv: (k) => store.envs.get(k),
      cacheGet: (k) => db?.kvGet(id + ':' + k), cacheSet: (k, v, ttl) => db?.kvSet(id + ':' + k, v, ttl),
      secret: (n) => (allowed.has(n) ? env[n] || undefined : undefined),
      alive: () => this.ok(),
      log: (m) => console.log(`[${id}] ${m}`),
      signal: this.abort.signal,
    };
  }

  start(delay = 0) {
    const missing = (this.adapter.requires ?? []).filter((k) => !this.env[k]);
    if (missing.length) { Object.assign(this.health, { state: 'dormant', missing }); this.store.setHealth({ ...this.health }); return; }
    const wait = this.restore(); this.store.setHealth({ ...this.health });
    this.timer = setTimeout(() => this.tick(), Math.max(delay, wait));
  }
  /** Reload the last good result; returns how long until this source is due again. */
  private restore(): number {
    if (!this.slow || !this.db) return 0;
    try {
      const k = this.db.kvGet(STATE + this.adapter.id); if (!k?.at) return 0; const now = Date.now(), live = (x: any) => !x.expires || x.expires > now; this.keep = k;
      for (const [s, l] of Object.entries<any[]>(k.ent)) this.store.setEntities(this.adapter.id, s, l.filter(live)); for (const [s, l] of Object.entries<any[]>(k.ev)) this.store.setEvents(this.adapter.id, s, l.filter(live)); for (const r of Object.values<any>(k.env)) this.store.setEnv(r);
      Object.assign(this.health, this.store.countBy(this.adapter.id), { lastSuccess: k.at, newestObservation: k.newest, state: now - k.at < this.staleAfter ? 'ok' : 'stale' }); return Math.max(0, k.at + this.adapter.intervalMs - now);
    } catch { return 0; }
  }
  stop() { clearTimeout(this.timer); this.abort.abort(); }

  private ok() {
    const h = this.health; h.lastSuccess = Date.now(); h.failures = 0; h.state = 'ok'; delete h.error;
  }
  async tick() {
    const a = this.adapter, h = this.health;
    if (this.abort.signal.aborted) return;
    h.lastAttempt = Date.now();
    let wait = a.intervalMs * (0.95 + Math.random() * 0.1), good = true;
    try {
      if (a.poll) await a.poll(this.ctx); else if (a.stream) { await a.stream(this.ctx); wait = 1000; }
      this.ok(); if (this.slow) { this.keep.at = Date.now(); this.keep.newest = h.newestObservation; try { this.db?.kvSet(STATE + a.id, this.keep, Math.max(3 * a.intervalMs, 864e5)); } catch { /* optional */ } }
    } catch (e: any) {
      good = false; h.failures++;
      h.error = String(e?.message ?? e).slice(0, 220);
      h.state = h.lastSuccess && Date.now() - h.lastSuccess < this.staleAfter ? 'stale' : 'error';
      // start from at most a minute so a slow daily source recovers from a blip long before tomorrow
      const base = Math.min(Math.min(Math.max(a.intervalMs, 5000), 60e3) * 2 ** Math.min(h.failures, 8), Math.max(Math.min(a.intervalMs, 3 * 3600e3), 15 * 60e3));
      wait = Math.max(base * (0.8 + Math.random() * 0.4), e instanceof HttpError ? (e.retryAfterMs ?? 0) : 0);
      if (!this.abort.signal.aborted && (h.failures & (h.failures - 1)) === 0) console.warn(`[${a.id}] ${h.error} (failure ${h.failures}, retry in ${Math.round(wait / 1000)}s)`);
    }
    h.latencyMs = Math.round(this.http.lastLatency) || undefined;
    Object.assign(h, this.store.countBy(a.id));
    this.store.setHealth({ ...h });
    try { this.db?.writeHealth(h, good); } catch { /* history is optional */ }
    if (!this.abort.signal.aborted) this.timer = setTimeout(() => this.tick(), wait);
  }
  get staleAfter() { return this.adapter.staleAfterMs ?? this.adapter.intervalMs * 4; }
  /** Called periodically: a source that silently stopped succeeding must not look healthy. */
  checkStale(now = Date.now()) {
    const h = this.health;
    if (h.state === 'ok' && h.lastSuccess && now - h.lastSuccess > this.staleAfter) { h.state = 'stale'; this.store.setHealth({ ...h }); }
  }
}
