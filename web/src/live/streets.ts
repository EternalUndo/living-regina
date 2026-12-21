import * as THREE from 'three';
import { mergeGeometries } from 'three/examples/jsm/utils/BufferGeometryUtils.js';
import type { Engine } from '../engine/engine.ts';
import { COMMON_FRAG, U } from '../engine/env.ts';
import { toX, toZ } from '../../../shared/geo.ts';
import { haloAt, popAt, vacuumAt } from './halo.ts';

/**
 * Street life at block level (simulated, driven by data): 3D cars on the real streets in the numbers the City's
 * 2024-25 traffic counts give for each street at this hour, and people on sidewalks and paths in the numbers the
 * community halo and where people live suggest. Cars keep to their lane, keep a gap, stop at signals and stop signs;
 * people go to shops and stops, wait there a while, and cross only where streets meet, waiting for the light at signals
 * (so railways and expressways, which they cannot cross elsewhere, empty the blocks along them). Children play at
 * playgrounds as their Jacobs "eyes" score suggests; skaters use rinks the City lists as open; swimmers only in season.
 * Everything here is simulated; nothing is a person or a vehicle observed.
 */
type Way = { id: number; c: number; one: number; lanes: number; spd: number; adt?: number; pts: [number, number, number][] };
type Tile = { ways: Way[]; nodes: { x: number; n: number; k: string }[]; dest: { x: number; n: number; k: string }[] };
type Edge = { a: number; b: number; len: number; c: number; one: number; lanes: number; v: number; adt: number; ax: number; az: number; bx: number; bz: number; hw: number };
type Node = { x: number; z: number; out: number[]; sig: boolean; stop: boolean };
type Car = { e: number; s: number; dir: 1 | -1; lane: number; v: number; vmax: number; wait: number; col: number };
type Ped = { e: number; s: number; dir: 1 | -1; side: 1 | -1; v: number; wait: number; tx: number; tz: number; dwell: number; x: number; z: number; mode: 0 | 1 | 2 | 3; ax: number; az: number; ph: number; col: number };

const NEAR = 1700, RADIUS = 900, MAX_CARS = 420, MAX_PEDS = 700;
const DEF_ADT = [30000, 20000, 15000, 9000, 4000, 450, 120];                // vehicles/day where the City has no count, by road class
const HOURLY = [0.6, 0.4, 0.3, 0.3, 0.5, 1.4, 3.6, 6.6, 7.3, 5.4, 5.1, 5.6, 6.2, 6.1, 6.2, 6.9, 8.0, 8.4, 6.6, 4.9, 4.0, 3.3, 2.4, 1.4]; // % of a day's traffic by hour
const WALK = [0.1, 0.05, 0.03, 0.02, 0.03, 0.1, 0.35, 0.8, 1, 0.9, 0.9, 1.1, 1.5, 1.3, 1.1, 1.2, 1.4, 1.5, 1.2, 1.0, 0.8, 0.6, 0.35, 0.2];
const CAR_COLS = [0xe8e8e8, 0x1f1f22, 0x8d9196, 0xb8bcc0, 0x2a3f66, 0x7a1d1d, 0x2f4a36, 0xc2a46b, 0x5b6b7a, 0xf2f2ee];
const PED_COLS = [0x2b3a55, 0x6b2e2e, 0x3d3d3d, 0x7a6a4f, 0x2e5a46, 0x5b4a7a, 0xb36b2e, 0x8a8a8a, 0x23324a, 0x9a3f5c];

function mat() {
  return new THREE.ShaderMaterial({
    uniforms: { ...U },
    vertexShader: 'varying vec3 vC; varying vec3 vN; varying vec3 vW; void main(){ vec4 w=modelMatrix*instanceMatrix*vec4(position,1.); vW=w.xyz; vN=normalize(mat3(modelMatrix*instanceMatrix)*normal);\n#ifdef USE_INSTANCING_COLOR\n vC=instanceColor;\n#else\n vC=vec3(.8);\n#endif\n gl_Position=projectionMatrix*viewMatrix*w; }',
    fragmentShader: COMMON_FRAG + 'varying vec3 vC; varying vec3 vN; varying vec3 vW; void main(){ vec3 n=normalize(vN); float d=max(dot(n,uSunDir),0.); vec3 c=vC*(uSunCol*(.25+.75*d)*.9+uSkyCol*(.55+.35*n.y)); gl_FragColor=vec4(fog(c,vW,cameraPosition),1.); }',
  });
}
function carGeometry() {
  const body = new THREE.BoxGeometry(4.4, 0.75, 1.8); body.translate(0, 0.55, 0);
  const cab = new THREE.BoxGeometry(2.3, 0.6, 1.6); cab.translate(-0.25, 1.22, 0);
  return mergeGeometries([body.toNonIndexed(), cab.toNonIndexed()])!;
}
function personGeometry() {
  const body = new THREE.CylinderGeometry(0.2, 0.24, 1.2, 6); body.translate(0, 0.6, 0);
  const head = new THREE.SphereGeometry(0.15, 6, 4); head.translate(0, 1.43, 0);
  return mergeGeometries([body.toNonIndexed(), head.toNonIndexed()])!;
}

export class Streets {
  private index: Set<string> | null = null; private tiles = new Map<string, Tile | 'loading'>(); private seen = new Set<number>();
  private nodes: Node[] = []; private key = new Map<string, number>(); private edges: Edge[] = []; private drive: number[] = []; private walk: number[] = [];
  private dest: { x: number; z: number; k: string }[] = []; private play: { x: number; z: number; r: number; kids: number; poly: [number, number][] | null; open: [number, number] }[] = [];
  private rinks: { x: number; z: number; open: boolean }[] = []; private pools: { x: number; z: number; open: boolean }[] = [];
  private cars: Car[] = []; private peds: Ped[] = []; private carMesh: THREE.InstancedMesh; private pedMesh: THREE.InstancedMesh;
  private m = new THREE.Matrix4(); private q = new THREE.Quaternion(); private p = new THREE.Vector3(); private sc = new THREE.Vector3(1, 1, 1); private col = new THREE.Color();
  on = true;

  constructor(private en: Engine) {
    this.carMesh = new THREE.InstancedMesh(carGeometry(), mat(), MAX_CARS); this.pedMesh = new THREE.InstancedMesh(personGeometry(), mat(), MAX_PEDS);
    for (const im of [this.carMesh, this.pedMesh]) { im.count = 0; im.frustumCulled = false; im.instanceColor = new THREE.InstancedBufferAttribute(new Float32Array(im.instanceMatrix.count * 3), 3); en.scene.add(im); }
    fetch('/city/s/index.json').then((r) => (r.ok ? r.json() : null)).then((d) => { if (d) this.index = new Set(d.tiles.map((t: number[]) => `${t[0]}_${t[1]}`)); }).catch(() => {});
    fetch('/city/rec.json').then((r) => (r.ok ? r.json() : null)).then((d) => d && this.recreation(d)).catch(() => {});
  }

  private recreation(d: any) {
    const P = (lon: number, lat: number): [number, number] => [toX(lon), toZ(lat)];
    for (const g of d.playgrounds ?? []) {
      if (g.access && g.access !== 'yes' && g.access !== 'permissive') continue;
      const [x, z] = P(g.lon, g.lat), poly = g.polygon ? (g.polygon as [number, number][]).map(([a, b]) => P(a, b)) : null;
      const r = poly ? Math.max(6, Math.sqrt(poly.reduce((s, [px, pz]) => Math.max(s, (px - x) ** 2 + (pz - z) ** 2), 0)) * 0.8) : 10;
      const hm = (t: string | null, dflt: number) => (t ? +t.split(':')[0] + +t.split(':')[1] / 60 : dflt);
      this.play.push({ x, z, r, kids: g.kids_peak ?? 6, poly, open: [hm(g.hours?.open, 8), hm(g.hours?.close, 21)] });
    }
    for (const k of d.rinks ?? []) if (k.kind !== 'indoor arena') { const [x, z] = P(k.lon, k.lat); this.rinks.push({ x, z, open: /open/i.test(String(k.status ?? k.status_text ?? '')) && !/closed/i.test(String(k.status ?? '')) }); }
    const month = new Date().getMonth();
    for (const k of d.pools ?? []) if (!/indoor/i.test(k.kind ?? '')) { const [x, z] = P(k.lon, k.lat); this.pools.push({ x, z, open: month >= 5 && month <= 8 }); }
  }

  private load(cx: number, cz: number) {
    if (!this.index) return;
    const n = -cz;
    for (let tx = Math.floor((cx - RADIUS) / 1000); tx <= Math.floor((cx + RADIUS) / 1000); tx++)
      for (let ty = Math.floor((n - RADIUS) / 1000); ty <= Math.floor((n + RADIUS) / 1000); ty++) {
        const k = `${tx}_${ty}`; if (!this.index.has(k) || this.tiles.has(k)) continue;
        this.tiles.set(k, 'loading');
        fetch(`/city/s/${k}.json`).then((r) => r.json()).then((t: Tile) => { this.tiles.set(k, t); this.add(t); }).catch(() => this.tiles.delete(k));
      }
  }
  private node(x: number, z: number) {
    const k = `${Math.round(x * 2)},${Math.round(z * 2)}`; let i = this.key.get(k);
    if (i === undefined) { i = this.nodes.length; this.nodes.push({ x, z, out: [], sig: false, stop: false }); this.key.set(k, i); }
    return i;
  }
  private add(t: Tile) {
    for (const w of t.ways) {
      if (this.seen.has(w.id)) continue; this.seen.add(w.id);
      for (let i = 0; i + 1 < w.pts.length; i++) {
        const [x0, n0] = w.pts[i], [x1, n1] = w.pts[i + 1], a = this.node(x0, -n0), b = this.node(x1, -n1), len = Math.hypot(x1 - x0, n1 - n0);
        if (len < 0.5) continue;
        const e = this.edges.length, hw = w.c <= 5 ? Math.max(1, w.lanes) * 1.7 + (w.one ? 0 : 0.3) : w.c === 6 ? 2 : 0;
        this.edges.push({ a, b, len, c: w.c, one: w.one, lanes: Math.max(1, w.lanes), v: w.spd / 3.6, adt: w.adt ?? DEF_ADT[Math.min(6, w.c)] ?? 0, ax: x0, az: -n0, bx: x1, bz: -n1, hw });
        this.nodes[a].out.push(e); this.nodes[b].out.push(e);
        if (w.c <= 6) this.drive.push(e);
        if (w.c >= 2 && w.c !== 6) this.walk.push(e);                          // no walking along motorways or trunk roads
      }
    }
    for (const c of t.nodes) {
      const i = this.key.get(`${Math.round(c.x * 2)},${Math.round(-c.n * 2)}`); if (i === undefined) continue;
      if (c.k === 'traffic_signals') this.nodes[i].sig = true; else if (c.k === 'stop') this.nodes[i].stop = true;
    }
    for (const d of t.dest) this.dest.push({ x: d.x, z: -d.n, k: d.k });
  }

  /** green for travel along the x axis on even half-minutes, along z on odd (each signal offset by its position) */
  private green(nd: Node, e: Edge, t: number) {
    const ax = Math.abs(e.bx - e.ax) > Math.abs(e.bz - e.az), phase = Math.floor((t + (nd.x * 0.37 + nd.z * 0.23)) / 30) % 2;
    return (phase === 0) === ax;
  }
  private pos(e: Edge, s: number, off: number, dir: 1 | -1) {
    const f = s / e.len, x = e.ax + (e.bx - e.ax) * f, z = e.az + (e.bz - e.az) * f, ux = (e.bx - e.ax) / e.len, uz = (e.bz - e.az) / e.len;
    return [x - uz * off * dir, z + ux * off * dir, Math.atan2(ux * dir, uz * dir)] as const;     // right-hand side of travel
  }
  private next(nodeI: number, from: number, allow: number[], weightAdt: boolean, tx?: number, tz?: number) {
    const nd = this.nodes[nodeI], opts = nd.out.filter((x) => x !== from && allow.includes(x));
    if (!opts.length) return -1;
    if (tx !== undefined && tz !== undefined) {                              // head for a destination
      let best = opts[0], bd = Infinity;
      for (const o of opts) { const e = this.edges[o], ox = e.a === nodeI ? e.bx : e.ax, oz = e.a === nodeI ? e.bz : e.az, d = Math.hypot(ox - tx, oz - tz) + Math.random() * 25; if (d < bd) { bd = d; best = o; } }
      return best;
    }
    if (!weightAdt) return opts[Math.floor(Math.random() * opts.length)];
    const tot = opts.reduce((s, o) => s + this.edges[o].adt + 50, 0); let r = Math.random() * tot;
    for (const o of opts) { r -= this.edges[o].adt + 50; if (r <= 0) return o; }
    return opts[opts.length - 1];
  }

  update(dt: number, wall: number, tempC = -5) {
    const pose = this.en.rig.pose, near = this.on && pose.dist < NEAR;
    U.uTrafficOn.value = near ? 0 : 1;                                       // 3D cars replace the painted traffic up close
    if (!near) { this.carMesh.count = 0; this.pedMesh.count = 0; this.cars.length = 0; this.peds.length = 0; return; }
    dt = Math.min(dt, 0.1); this.load(pose.x, pose.z);
    const t = performance.now() / 1000, d = new Date(wall), hr = Number(new Intl.DateTimeFormat('en-CA', { timeZone: 'America/Regina', hour: 'numeric', hourCycle: 'h23' }).format(d)) + d.getMinutes() / 60, hi = Math.floor(hr) % 24;
    const cx = pose.x, cz = pose.z, R2 = RADIUS * RADIUS, inR = (x: number, z: number) => (x - cx) ** 2 + (z - cz) ** 2 < R2;
    const cold = Math.max(0.35, Math.min(1, 1 + Math.min(0, tempC) / 40)), dark = U.uLamps.value > 0.5 ? 0.6 : 1;   // fewer people out in deep cold and after dark

    // cars: as many on each nearby street as its daily count gives for this hour (density = flow / speed)
    const nearDrive = this.drive.filter((e) => { const E = this.edges[e]; return inR((E.ax + E.bx) / 2, (E.az + E.bz) / 2); });
    let want = 0; for (const e of nearDrive) { const E = this.edges[e]; want += ((E.adt * HOURLY[hi]) / 100 / (E.v * 3.6)) * (E.len / 1000); }
    want = Math.min(MAX_CARS, Math.round(want));
    while (this.cars.length < want && nearDrive.length) {
      let e = nearDrive[Math.floor(Math.random() * nearDrive.length)], E = this.edges[e];
      if (Math.random() * 30000 > E.adt + 300) continue;                    // busier streets get more cars
      const dir: 1 | -1 = E.one === -1 ? -1 : E.one === 1 ? 1 : Math.random() < 0.5 ? 1 : -1;
      this.cars.push({ e, s: Math.random() * E.len, dir, lane: Math.floor(Math.random() * Math.max(1, E.one ? E.lanes : Math.floor(E.lanes / 2))), v: E.v * 0.8, vmax: E.v * (0.9 + Math.random() * 0.2), wait: 0, col: CAR_COLS[Math.floor(Math.random() * CAR_COLS.length)] });
      void e;
    }
    if (this.cars.length > want + 20) this.cars.length = want;
    const ahead = new Map<string, number[]>();                              // positions on each edge+direction+lane, for gaps
    for (const c of this.cars) { const k = `${c.e}:${c.dir}:${c.lane}`; (ahead.get(k) ?? ahead.set(k, []).get(k)!).push(c.s * c.dir); }
    for (let i = this.cars.length - 1; i >= 0; i--) {
      const c = this.cars[i], E = this.edges[c.e], endNode = c.dir === 1 ? E.b : E.a, left = c.dir === 1 ? E.len - c.s : c.s, nd = this.nodes[endNode];
      if (c.wait > 0) { c.wait -= dt; continue; }
      let target = c.vmax;
      const list = ahead.get(`${c.e}:${c.dir}:${c.lane}`) ?? [];
      for (const o of list) { const gap = o - c.s * c.dir; if (gap > 0.1 && gap < 9 + c.v * 1.2) target = Math.min(target, Math.max(0, (gap - 7) / 1.5)); }
      if (left < 14 && nd.sig && !this.green(nd, E, t)) target = Math.min(target, Math.max(0, (left - 3) / 1.5));
      c.v += Math.max(-6 * dt, Math.min(2.5 * dt, target - c.v)); c.s += c.v * dt * c.dir;
      if ((c.dir === 1 && c.s >= E.len) || (c.dir === -1 && c.s <= 0)) {
        if (nd.stop) c.wait = 1.2;
        const n2 = this.next(endNode, c.e, this.drive, true);
        const N2 = n2 >= 0 ? this.edges[n2] : null;
        if (!N2 || !inR(nd.x, nd.z) || (N2.one === 1 && N2.a !== endNode) || (N2.one === -1 && N2.b !== endNode)) { this.cars.splice(i, 1); continue; }
        c.e = n2; c.dir = N2.a === endNode ? 1 : -1; c.s = c.dir === 1 ? 0 : N2.len; c.lane = Math.min(c.lane, Math.max(0, (N2.one ? N2.lanes : Math.floor(N2.lanes / 2)) - 1)); c.vmax = N2.v * (0.9 + Math.random() * 0.2);
      }
    }

    // people: walkers wherever the halo and homes say people are, more by day and in mild weather
    const nearWalk = this.walk.filter((e) => { const E = this.edges[e]; return inR((E.ax + E.bx) / 2, (E.az + E.bz) / 2); });
    let pw = 0; for (const e of nearWalk) { const E = this.edges[e], mx = (E.ax + E.bx) / 2, mz = (E.az + E.bz) / 2; pw += (E.len / 100) * (0.08 + haloAt(mx, mz) / 400 + popAt(mx, mz) / 4000) * (1 - 0.6 * vacuumAt(mx, mz)); }
    let kidsWant = 0; const openPlay = this.play.filter((g) => inR(g.x, g.z) && hr >= g.open[0] && hr < g.open[1]);
    for (const g of openPlay) kidsWant += g.kids * cold * cold * (dark < 1 ? 0.15 : 1) * 0.5;
    const skaters = this.rinks.filter((r) => r.open && inR(r.x, r.z)), swimmers = this.pools.filter((p) => p.open && inR(p.x, p.z));
    const wantPeds = Math.min(MAX_PEDS, Math.round(pw * WALK[hi] * cold * dark + kidsWant + skaters.length * 12 * (hr > 9 && hr < 21 ? 1 : 0.1) + swimmers.length * 25 * (hr > 9 && hr < 20 ? 1 : 0)));
    let tries = 0;
    while (this.peds.length < wantPeds && nearWalk.length && tries++ < 200) {
      const roll = Math.random() * (pw * WALK[hi] + kidsWant + skaters.length * 12 + swimmers.length * 25 + 1e-6);
      if (roll < kidsWant && openPlay.length) { const g = openPlay[Math.floor(Math.random() * openPlay.length)]; this.peds.push(this.spot(g.x, g.z, g.r, 1)); continue; }
      if (roll < kidsWant + skaters.length * 12 && skaters.length) { const r = skaters[Math.floor(Math.random() * skaters.length)]; this.peds.push(this.spot(r.x, r.z, 14, 2)); continue; }
      if (roll < kidsWant + skaters.length * 12 + swimmers.length * 25 && swimmers.length) { const p = swimmers[Math.floor(Math.random() * swimmers.length)]; this.peds.push(this.spot(p.x, p.z, 10, 3)); continue; }
      const e = nearWalk[Math.floor(Math.random() * nearWalk.length)], E = this.edges[e], s = Math.random() * E.len;
      const ds = this.dest.filter((q) => Math.hypot(q.x - E.ax, q.z - E.az) < 450), tgt = ds.length ? ds[Math.floor(Math.random() * ds.length)] : null;
      this.peds.push({ e, s, dir: Math.random() < 0.5 ? 1 : -1, side: Math.random() < 0.5 ? 1 : -1, v: 1.1 + Math.random() * 0.5, wait: 0, tx: tgt?.x ?? NaN, tz: tgt?.z ?? NaN, dwell: 0, x: 0, z: 0, mode: 0, ax: 0, az: 0, ph: Math.random() * 6, col: PED_COLS[Math.floor(Math.random() * PED_COLS.length)] });
    }
    if (this.peds.length > wantPeds + 30) this.peds.length = wantPeds;
    for (let i = this.peds.length - 1; i >= 0; i--) {
      const p = this.peds[i]; p.ph += dt * (p.mode === 2 ? 1.6 : 6);
      if (p.mode) {                                                          // play, skate, swim around a spot
        if (p.mode === 2) { const a = p.ph * 0.25; p.x = p.ax + Math.cos(a) * 11; p.z = p.az + Math.sin(a) * 6; }
        else { p.dwell -= dt; if (p.dwell <= 0) { p.tx = p.ax + (Math.random() - 0.5) * 2 * (p.mode === 3 ? 9 : 12); p.tz = p.az + (Math.random() - 0.5) * 2 * (p.mode === 3 ? 5 : 12); p.dwell = 2 + Math.random() * 5; }
          const dx = p.tx - p.x, dz = p.tz - p.z, dd = Math.hypot(dx, dz); if (dd > 0.2) { const sp = p.mode === 3 ? 0.6 : 1.8; p.x += (dx / dd) * sp * dt; p.z += (dz / dd) * sp * dt; } }
        continue;
      }
      if (p.wait > 0) { p.wait -= dt; continue; }
      if (p.dwell > 0) { p.dwell -= dt; if (p.dwell <= 0) { this.peds.splice(i, 1); } continue; }       // went inside
      const E = this.edges[p.e]; p.s += p.v * dt * p.dir;
      if (!Number.isNaN(p.tx)) { const [x, z] = this.pos(E, Math.min(E.len, Math.max(0, p.s)), 0, p.dir); if (Math.hypot(x - p.tx, z - p.tz) < 14) { p.dwell = 20 + Math.random() * 160; continue; } }
      if (p.s > E.len || p.s < 0) {
        const endNode = p.s > E.len ? E.b : E.a, nd = this.nodes[endNode];
        p.s = Math.min(E.len, Math.max(0, p.s));
        const n2 = this.next(endNode, p.e, this.walk, false, Number.isNaN(p.tx) ? undefined : p.tx, Number.isNaN(p.tz) ? undefined : p.tz);
        if (n2 < 0 || !inR(nd.x, nd.z)) { this.peds.splice(i, 1); continue; }
        const crossing = nd.out.filter((o) => this.edges[o].c <= 5).length >= 3;
        if (crossing && nd.sig && !this.green(nd, this.edges[n2], t)) { p.wait = 1 + Math.random() * 3; p.s = endNode === E.b ? E.len - 0.01 : 0.01; continue; }   // wait for the walk light
        if (crossing && !nd.sig && Math.random() < 0.5) p.wait = 0.6 + Math.random();                                        // look both ways
        const N2 = this.edges[n2]; p.e = n2; p.dir = N2.a === endNode ? 1 : -1; p.s = p.dir === 1 ? 0 : N2.len;
      }
    }
    this.draw(t);
  }
  private spot(x: number, z: number, r: number, mode: 1 | 2 | 3): Ped {
    return { e: 0, s: 0, dir: 1, side: 1, v: 0, wait: 0, tx: x, tz: z, dwell: Math.random() * 3, x: x + (Math.random() - 0.5) * r, z: z + (Math.random() - 0.5) * r, mode, ax: x, az: z, ph: Math.random() * 25, col: PED_COLS[Math.floor(Math.random() * PED_COLS.length)] };
  }
  private draw(t: number) {
    const h = (x: number, z: number) => this.en.city.height(x, z);
    let n = 0;
    for (const c of this.cars) {
      const E = this.edges[c.e], off = E.one ? (c.lane + 0.5 - E.lanes / 2) * 3.4 : (c.lane + 0.5) * 3.4, [x, z, yaw] = this.pos(E, c.s, off, c.dir);
      this.p.set(x, h(x, z), z); this.q.setFromAxisAngle(THREE.Object3D.DEFAULT_UP, yaw - Math.PI / 2); this.m.compose(this.p, this.q, this.sc);
      this.carMesh.setMatrixAt(n, this.m); this.carMesh.setColorAt(n, this.col.setHex(c.col)); n++;
    }
    this.carMesh.count = n; this.carMesh.instanceMatrix.needsUpdate = true; if (this.carMesh.instanceColor) this.carMesh.instanceColor.needsUpdate = true;
    n = 0;
    for (const p of this.peds) {
      let x = p.x, z = p.z, yaw = 0, kid = p.mode === 1 && Math.sin(p.ph * 0.07) > -0.3;
      if (!p.mode) { const E = this.edges[p.e], off = E.c <= 5 ? (E.hw + 2.6) * p.side * p.dir : 0.6 * p.side; [x, z, yaw] = this.pos(E, Math.min(E.len, Math.max(0, p.s)), off, p.dir); }
      const bob = p.wait > 0 || p.dwell > 0 ? 0 : Math.abs(Math.sin(p.ph)) * 0.05, s = kid ? 0.62 : 1;
      this.p.set(x, h(x, z) + bob + (p.mode === 3 ? -1.1 : 0), z); this.q.setFromAxisAngle(THREE.Object3D.DEFAULT_UP, yaw); this.sc.set(s, s, s); this.m.compose(this.p, this.q, this.sc); this.sc.set(1, 1, 1);
      this.pedMesh.setMatrixAt(n, this.m); this.pedMesh.setColorAt(n, this.col.setHex(p.col)); n++;
    }
    this.pedMesh.count = n; this.pedMesh.instanceMatrix.needsUpdate = true; if (this.pedMesh.instanceColor) this.pedMesh.instanceColor.needsUpdate = true;
    void t;
  }
}
