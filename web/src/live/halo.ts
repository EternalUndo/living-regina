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
  loadVacuum();
  for (let i = 0; i < N * N; i++) sum[i] *= 1 - VAC_DAMP * vac[i];            // a border vacuum damps the life beside it
  const top = Math.log1p(TOP / REF);
  for (let i = 0; i < N * N; i++) data[i] = Math.min(255, Math.round((255 * Math.log1p(sum[i] / REF)) / top));
  tex.needsUpdate = true;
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
