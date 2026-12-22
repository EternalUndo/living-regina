import * as THREE from 'three';
import { CITY } from '../../../shared/city.ts';
import { toX, toZ } from '../../../shared/geo.ts';
import { U } from '../engine/env.ts';

/**
 * The community halo on the ground: env 'halo' gives points [lat, lon, weighted people]. Each spreads as a soft disc
 * (a walk of about ten minutes); overlapping halos add with no ceiling, and the sum is shown on a log scale so a corner
 * with several gatherings stands out from one large one without everything washing out.
 */
const N = 512, SIGMA = 260, REF = 25, TOP = 6000;   // retuned 2026-12-21 for staff-based service sizes: ~6 % of the frame glows, the busiest places as bright cores
const data = new Uint8Array(N * N), sum = new Float32Array(N * N);
const tex = new THREE.DataTexture(data, N, N, THREE.RedFormat, THREE.UnsignedByteType);
tex.magFilter = tex.minFilter = THREE.LinearFilter; tex.wrapS = tex.wrapT = THREE.ClampToEdgeWrapping; tex.needsUpdate = true;
const b = CITY.bounds, x0 = toX(b.west), z0 = toZ(b.north), w = toX(b.east) - x0, h = toZ(b.south) - z0;
U.uHaloTex.value = tex; U.uHaloBox.value.set(x0, z0, w, h);

let last: unknown;
export function updateHalo(env: { points?: [number, number, number][] } | undefined) {
  if (!env || env === last) return; last = env;
  sum.fill(0);
  const px = w / N, pz = h / N, rx = Math.ceil((3 * SIGMA) / px), rz = Math.ceil((3 * SIGMA) / pz), k = -1 / (2 * SIGMA * SIGMA);
  for (const [lat, lon, s] of env.points ?? []) {
    if (!(s > 0)) continue;
    const cx = (toX(lon) - x0) / px, cz = (toZ(lat) - z0) / pz;
    for (let j = Math.max(0, Math.floor(cz - rz)); j <= Math.min(N - 1, Math.ceil(cz + rz)); j++) {
      const dz = (j + 0.5 - cz) * pz;
      for (let i = Math.max(0, Math.floor(cx - rx)); i <= Math.min(N - 1, Math.ceil(cx + rx)); i++) {
        const dx = (i + 0.5 - cx) * px; sum[j * N + i] += s * Math.exp((dx * dx + dz * dz) * k);
      }
    }
  }
  loadVacuum(); loadSentimentInputs(); raw.set(sum); weights = (env as any).sentiment ?? weights;
  for (let i = 0; i < N * N; i++) sum[i] *= 1 - VAC_DAMP * vac[i];            // a border vacuum damps the life beside it
  const top = Math.log1p(TOP / REF);
  for (let i = 0; i < N * N; i++) data[i] = Math.min(255, Math.round((255 * Math.log1p(sum[i] / REF)) / top));
  tex.needsUpdate = true; sentimentDirty = true;
}

/** Where people live (city/pop.json: residents on a 50 m grid, from the Regina data store): a static teal glow. */
const pdata = new Uint8Array(N * N), psum = new Float32Array(N * N);
const ptex = new THREE.DataTexture(pdata, N, N, THREE.RedFormat, THREE.UnsignedByteType);
ptex.magFilter = ptex.minFilter = THREE.LinearFilter; ptex.needsUpdate = true; U.uPopTex.value = ptex;
let popLoaded = false;
export function loadPopulation() {
  if (popLoaded) return; popLoaded = true;
  fetch('/city/pop.json').then((r) => (r.ok ? r.json() : null)).then((d: { cells: [number, number, number][] } | null) => {
    if (!d) return;
    const px = w / N, pz = h / N, S = 110, R = Math.ceil((3 * S) / px), k = -1 / (2 * S * S);
    for (const [x, n, v] of d.cells) {
      const cx = (x - x0) / px, cz = (-n - z0) / pz;                     // bake frame (n north) to world (z south)
      for (let j = Math.max(0, Math.floor(cz - R)); j <= Math.min(N - 1, Math.ceil(cz + R)); j++)
        for (let i = Math.max(0, Math.floor(cx - R)); i <= Math.min(N - 1, Math.ceil(cx + R)); i++) {
          const dx = (i + 0.5 - cx) * px, dz = (j + 0.5 - cz) * pz; psum[j * N + i] += v * Math.exp((dx * dx + dz * dz) * k);
        }
    }
    const ref = 120, top = Math.log1p(1500 / ref);   // detached-house blocks a soft tint, apartments and downtown bright
    for (let i = 0; i < N * N; i++) pdata[i] = Math.min(255, Math.round((255 * Math.log1p(psum[i] / ref)) / top));
    ptex.needsUpdate = true;
  }).catch(() => { popLoaded = false; });
}

/** What the glows hold at a world point (x, z): weighted people gathered nearby (halo) and residents nearby (population). */
function at(a: Float32Array, x: number, z: number) {
  const i = Math.floor(((x - x0) / w) * N), j = Math.floor(((z - z0) / h) * N);
  return i >= 0 && j >= 0 && i < N && j < N ? a[j * N + i] : 0;
}
export const haloAt = (x: number, z: number) => at(sum, x, z);
export const popAt = (x: number, z: number) => { loadPopulation(); return at(psum, x, z); };

/** Border vacuums (city/vacuum.json, after Jacobs ch. 14): 0..1 on the same frame; damps the halo and street life. */
const VAC_DAMP = 0.6, vac = new Float32Array(N * N), vdata = new Uint8Array(N * N);
const vtex = new THREE.DataTexture(vdata, N, N, THREE.RedFormat, THREE.UnsignedByteType);
vtex.magFilter = vtex.minFilter = THREE.LinearFilter; vtex.needsUpdate = true; U.uVacTex.value = vtex;
let vacLoaded = false;
export function loadVacuum() {
  if (vacLoaded) return; vacLoaded = true;
  fetch('/city/vacuum.json').then((r) => (r.ok ? r.json() : null)).then((d: { cell: number; cells: [number, number, number][] } | null) => {
    if (!d) return;
    const px = w / N, pz = h / N, rr = Math.max(1, Math.round(d.cell / px / 2));
    for (const [x, n, v] of d.cells) {
      const ci = Math.floor((x - x0) / px), cj = Math.floor((-n - z0) / pz);
      for (let j = cj - rr; j <= cj + rr; j++) for (let i = ci - rr; i <= ci + rr; i++) if (i >= 0 && j >= 0 && i < N && j < N) vac[j * N + i] = Math.max(vac[j * N + i], v);
    }
    for (let i = 0; i < N * N; i++) vdata[i] = Math.round(255 * vac[i]);
    vtex.needsUpdate = true; last = undefined;                               // redraw the halo with the damping
  }).catch(() => { vacLoaded = false; });
}
export const vacuumAt = (x: number, z: number) => { loadVacuum(); return at(vac, x, z); };

/**
 * Aggregate social sentiment, -100 (deepest degradation) to +100: a transparent index from every field the map holds.
 * Positives: the community halo (people gathered: congregations, organizations, libraries, events, amenities), residents
 * nearby (Jacobs's eyes), playgrounds weighted by their eyes score. Negatives: reported crime rate (smoothed by area,
 * never a location), border vacuums, traffic intensity. Each is normalised 0..1 on a log scale; score = 100 tanh(k (P - N)).
 * Weights come from cities/regina/halo/rules.json "sentiment" (sent with env 'halo'). An index to read with its parts, not a verdict.
 */
type W = { k: number; halo: number; residents: number; play: number; crime: number; vacuum: number; traffic: number };
let weights: W = { k: 1.5, halo: 1.0, residents: 0.35, play: 0.4, crime: 0.9, vacuum: 0.7, traffic: 0.5 };
const raw = new Float32Array(N * N), crimeG = new Float32Array(N * N), trafG = new Float32Array(N * N), playG = new Float32Array(N * N);
const sdata = new Uint8Array(N * N), stex = new THREE.DataTexture(sdata, N, N, THREE.RedFormat, THREE.UnsignedByteType);
stex.magFilter = stex.minFilter = THREE.LinearFilter; stex.needsUpdate = true; U.uSentTex.value = stex;
let inputs = false, sentimentDirty = true;
function splat(cells: [number, number, number][], cell: number, into: Float32Array, max = false) {
  const px = w / N, pz = h / N, rr = Math.max(1, Math.ceil(cell / px / 2));   // cover the whole cell: a 100 m cell is about 2 pixels
  for (const [x, n, v] of cells) {
    const ci = Math.floor((x - x0) / px), cj = Math.floor((-n - z0) / pz);
    for (let j = cj - rr; j <= cj + rr; j++) for (let i = ci - rr; i <= ci + rr; i++) if (i >= 0 && j >= 0 && i < N && j < N) into[j * N + i] = max ? Math.max(into[j * N + i], v) : v;
  }
}
function loadSentimentInputs() {
  if (inputs) return; inputs = true;
  const j = (u: string) => fetch(u).then((r) => (r.ok ? r.json() : null)).catch(() => null);
  Promise.all([j('/city/crime.json'), j('/city/traffic.json'), j('/city/rec.json')]).then(([c, t, r]) => {
    if (c) splat(c.cells.map((q: number[]) => [q[0], q[1], q[2]] as [number, number, number]), c.cell, crimeG);
    if (t) splat(t.cells, t.cell, trafG);
    if (r) { const S = 150, px = w / N, k2 = -1 / (2 * S * S), R = Math.ceil((3 * S) / px);
      for (const g of r.playgrounds ?? []) { if (g.access && g.access !== 'yes') continue; const cx = (toX(g.lon) - x0) / px, cz = (toZ(g.lat) - z0) / (h / N), v = (g.eyes ?? 0.5) * (g.kids_peak ?? 8);
        for (let jj = Math.max(0, Math.floor(cz - R)); jj <= Math.min(N - 1, Math.ceil(cz + R)); jj++) for (let ii = Math.max(0, Math.floor(cx - R)); ii <= Math.min(N - 1, Math.ceil(cx + R)); ii++) {
          const dx = (ii + 0.5 - cx) * px, dz = (jj + 0.5 - cz) * (h / N); playG[jj * N + ii] += v * Math.exp((dx * dx + dz * dz) * k2); } } }
    sentimentDirty = true;
  });
  loadPopulation(); loadVacuum();
}
const nl = (v: number, ref: number, top: number) => Math.min(1, Math.log1p(Math.max(0, v) / ref) / Math.log1p(top / ref));
function parts(i: number) {
  return { halo: nl(raw[i], 60, 6000), residents: nl(psum[i], 120, 1500), play: nl(playG[i], 2, 40), crime: nl(crimeG[i], 40, 600), vacuum: vac[i], traffic: nl(trafG[i], 20000, 400000) };
}
function score(p: ReturnType<typeof parts>) {
  const P = weights.halo * p.halo + weights.residents * p.residents + weights.play * p.play, Nn = weights.crime * p.crime + weights.vacuum * p.vacuum + weights.traffic * p.traffic;
  return Math.round(100 * Math.tanh(weights.k * (P - Nn)));
}
/** Recompute the overlay when an input changed (cheap enough to do at most every few seconds). */
export function updateSentiment(on: boolean) {
  U.uSentOn.value = on ? 1 : 0; if (!on) return;
  loadSentimentInputs(); if (!sentimentDirty) return; sentimentDirty = false;
  for (let i = 0; i < N * N; i++) sdata[i] = Math.max(0, Math.min(255, Math.round(127.5 + 1.275 * score(parts(i)))));
  stex.needsUpdate = true;
}
/** The score at a world point with each factor's share, for the click card. */
export function sentimentAt(x: number, z: number) {
  const i = Math.floor(((x - x0) / w) * N), j = Math.floor(((z - z0) / h) * N); if (i < 0 || j < 0 || i >= N || j >= N) return null;
  const p = parts(j * N + i), W_ = weights;
  return { score: score(p), plus: [['Community halo (people gathered)', W_.halo * p.halo], ['Residents nearby (eyes on the street)', W_.residents * p.residents], ['Playgrounds and their eyes', W_.play * p.play]] as [string, number][],
    minus: [['Reported crime rate (smoothed, by area)', W_.crime * p.crime], ['Border vacuum (Jacobs)', W_.vacuum * p.vacuum], ['Traffic intensity', W_.traffic * p.traffic]] as [string, number][] };
}
