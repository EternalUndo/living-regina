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
type Node = { x: number; z: number; out: number[]; sig: boolean; stop: boolean; xing: boolean };
type Car = { e: number; s: number; dir: 1 | -1; lane: number; v: number; vmax: number; wait: number; col: number };
type Ped = { e: number; s: number; dir: 1 | -1; side: 1 | -1; v: number; wait: number; tx: number; tz: number; dwell: number; x: number; z: number; mode: 0 | 1 | 2 | 3 | 4 | 5; ax: number; az: number; ph: number; col: number; pants: number; skin: number; hair: number; run?: boolean; yaw?: number };
type Boat = { x: number; z: number; tx: number; tz: number; v: number; crew: number; ph: number; cols: number[] };
export type Wx = { tempC?: number; wx?: string; snowMmH?: number; snowDepthM?: number; ice?: number };

const NEAR = 1700, RADIUS = 900, MAX_CARS = 420, MAX_PEDS = 700;
const DEF_ADT = [30000, 20000, 15000, 9000, 4000, 450, 120];                // vehicles/day where the City has no count, by road class
const HOURLY = [0.6, 0.4, 0.3, 0.3, 0.5, 1.4, 3.6, 6.6, 7.3, 5.4, 5.1, 5.6, 6.2, 6.1, 6.2, 6.9, 8.0, 8.4, 6.6, 4.9, 4.0, 3.3, 2.4, 1.4]; // % of a day's traffic by hour
const WALK = [0.1, 0.05, 0.03, 0.02, 0.03, 0.1, 0.35, 0.8, 1, 0.9, 0.9, 1.1, 1.5, 1.3, 1.1, 1.2, 1.4, 1.5, 1.2, 1.0, 0.8, 0.6, 0.35, 0.2];
const CAR_COLS = [0xf2f2ee, 0x1f1f22, 0x8d9196, 0xc8ccd0, 0x2a4f8a, 0xb3261e, 0x2f6a46, 0xd8b45a, 0x5b6b7a, 0xffffff, 0x3a3a40];
// figurine colours: bright tops as in a model diorama, sober trousers, a range of skin tones and hair
const SHIRT = [0xf2c230, 0xd8342c, 0xf08a24, 0xf4f1ea, 0x2f6fd0, 0x3a9a4a, 0xe86a9a, 0x1f1f24, 0x8a4fc0, 0x2bb3c0, 0xc9c2b0];
const PANTS = [0x22304a, 0x1c1c20, 0x6b5c45, 0x55585e, 0x3a4f78, 0x2e2a28];
const SKIN = [0xf1c9a5, 0xe0ac84, 0xc68a62, 0x9c6844, 0x6e4a32, 0xf6d9bd];
const HAIR = [0x1d1713, 0x3b2a1e, 0x6b4a2b, 0xc9a35e, 0x8c8c8c, 0x4a2a1a];
const pick = (a: number[]) => a[Math.floor(Math.random() * a.length)];

function mat(gloss = 0) {
  return new THREE.ShaderMaterial({
    uniforms: { ...U, uGloss: { value: gloss } },
    vertexShader: 'varying vec3 vC; varying vec3 vN; varying vec3 vW; void main(){ vec4 w=modelMatrix*instanceMatrix*vec4(position,1.); vW=w.xyz; vN=normalize(mat3(modelMatrix*instanceMatrix)*normal);\n#ifdef USE_INSTANCING_COLOR\n vC=instanceColor;\n#else\n vC=vec3(.8);\n#endif\n gl_Position=projectionMatrix*viewMatrix*w; }',
    fragmentShader: COMMON_FRAG + 'uniform float uGloss; varying vec3 vC; varying vec3 vN; varying vec3 vW; void main(){ vec3 n=normalize(vN); float d=max(dot(n,uSunDir),0.); vec3 V=normalize(cameraPosition-vW); vec3 c=vC*(uSunCol*(.28+.8*d)*.9+uSkyCol*(.55+.35*n.y)); c+=uGloss*uSunCol*pow(max(dot(reflect(-uSunDir,n),V),0.),40.)*.55+uGloss*.12*uSkyCol*pow(1.-max(dot(n,V),0.),3.); gl_FragColor=vec4(fog(c,vW,cameraPosition),1.); }',
  });
}
/** A model car: a rounded side profile extruded to its width, a dark glass cabin, four wheels. */
function carParts() {
  const body = new THREE.Shape([[-2.2, 0.28], [2.2, 0.28], [2.27, 0.72], [1.45, 0.86], [0.75, 1.32], [-1.05, 1.36], [-1.95, 0.92], [-2.27, 0.78]].map(([x, y]) => new THREE.Vector2(x, y)));
  const b = new THREE.ExtrudeGeometry(body, { depth: 1.7, bevelEnabled: true, bevelThickness: 0.05, bevelSize: 0.05, bevelSegments: 1, steps: 1 }); b.translate(0, 0, -0.85);
  const win = new THREE.Shape([[1.38, 0.9], [0.72, 1.3], [-1.0, 1.33], [-1.8, 0.94]].map(([x, y]) => new THREE.Vector2(x, y)));
  const g = new THREE.ExtrudeGeometry(win, { depth: 1.78, bevelEnabled: false }); g.translate(0, 0, -0.89);
  const wheels = [[1.38, 0.86], [1.38, -0.86], [-1.38, 0.86], [-1.38, -0.86]].map(([x, z]) => { const c = new THREE.CylinderGeometry(0.33, 0.33, 0.24, 10); c.rotateX(Math.PI / 2); c.translate(x, 0.33, z); return c.toNonIndexed(); });
  return { body: b.index ? b.toNonIndexed() : b, glass: g.index ? g.toNonIndexed() : g, wheels: mergeGeometries(wheels)! };
}
/** A model figure, 1.7 m: legs hang from the hip (origin) so they can swing; torso, head and hair stand on the ground. */
function figureParts() {
  const leg = new THREE.CylinderGeometry(0.075, 0.065, 0.8, 5); leg.translate(0, -0.4, 0);
  const torso = new THREE.CylinderGeometry(0.16, 0.2, 0.64, 7); torso.translate(0, 1.1, 0);
  const arms = new THREE.CylinderGeometry(0.05, 0.05, 0.56, 4); const a1 = arms.clone(); a1.translate(0.22, 1.1, 0); arms.translate(-0.22, 1.1, 0);
  const head = new THREE.SphereGeometry(0.125, 8, 6); head.translate(0, 1.55, 0);
  const hair = new THREE.SphereGeometry(0.135, 8, 4, 0, Math.PI * 2, 0, Math.PI * 0.55); hair.translate(0, 1.565, 0.005);
  return { leg: leg.toNonIndexed(), top: mergeGeometries([torso.toNonIndexed(), arms.toNonIndexed(), a1.toNonIndexed()])!, head: head.toNonIndexed(), hair: hair.toNonIndexed() };
}

export class Streets {
  private index: Set<string> | null = null; private tiles = new Map<string, Tile | 'loading'>(); private seen = new Set<number>();
  private nodes: Node[] = []; private key = new Map<string, number>(); private edges: Edge[] = []; private drive: number[] = []; private walk: number[] = [];
  private dest: { x: number; z: number; k: string }[] = []; private play: { x: number; z: number; r: number; kids: number; poly: [number, number][] | null; open: [number, number] }[] = [];
  private rinks: { x: number; z: number; open: boolean }[] = []; private pools: { x: number; z: number; open: boolean }[] = [];
  private cars: Car[] = []; private peds: Ped[] = []; private car: Record<'body' | 'glass' | 'wheels', THREE.InstancedMesh>; private fig: Record<'legL' | 'legR' | 'top' | 'head' | 'hair', THREE.InstancedMesh>;
  private boats: Boat[] = []; private lakes: [number, number][][] = []; private tool: Record<'shovel' | 'rake', THREE.InstancedMesh>; private boatMesh: THREE.InstancedMesh; private crew: Record<'top' | 'head', THREE.InstancedMesh>;
  private poles!: THREE.InstancedMesh; private heads!: THREE.InstancedMesh; private lamps!: THREE.InstancedMesh; private signals: { x: number; z: number; yaw: number; node: number; edge: number }[] = [];
  private zebra: THREE.InstancedMesh; private zebraN = 0; private zebraDirty = false; private xings: { x: number; z: number; ux: number; uz: number; w: number }[] = [];
  private m = new THREE.Matrix4(); private q = new THREE.Quaternion(); private p = new THREE.Vector3(); private sc = new THREE.Vector3(1, 1, 1); private col = new THREE.Color();
  on = true;

  constructor(private en: Engine) {
    const inst = (g: THREE.BufferGeometry, n: number, gloss = 0) => { const im = new THREE.InstancedMesh(g, mat(gloss), n); im.count = 0; im.frustumCulled = false; im.instanceColor = new THREE.InstancedBufferAttribute(new Float32Array(n * 3), 3); en.scene.add(im); return im; };
    const cp = carParts(), fp = figureParts();
    this.car = { body: inst(cp.body, MAX_CARS, 1), glass: inst(cp.glass, MAX_CARS, 1), wheels: inst(cp.wheels, MAX_CARS) };
    this.fig = { legL: inst(fp.leg, MAX_PEDS), legR: inst(fp.leg, MAX_PEDS), top: inst(fp.top, MAX_PEDS), head: inst(fp.head, MAX_PEDS), hair: inst(fp.hair, MAX_PEDS) };
    const handle = () => { const c = new THREE.CylinderGeometry(0.02, 0.02, 1.2, 4); c.translate(0, -0.6, 0); return c.toNonIndexed(); };
    const blade = new THREE.BoxGeometry(0.36, 0.03, 0.32); blade.translate(0, -1.2, 0.1); const head = new THREE.BoxGeometry(0.55, 0.05, 0.06); head.translate(0, -1.2, 0.03);
    this.tool = { shovel: inst(mergeGeometries([handle(), blade.toNonIndexed()])!, 300), rake: inst(mergeGeometries([handle(), head.toNonIndexed()])!, 300) };
    const shell = new THREE.CylinderGeometry(0.22, 0.22, 1, 8); shell.rotateX(Math.PI / 2); shell.scale(1, 0.5, 1); this.boatMesh = inst(shell.toNonIndexed(), 40, 1);
    this.crew = { top: inst(fp.top, 200), head: inst(fp.head, 200) };
    fetch('/city/water.json').then((r) => (r.ok ? r.json() : null)).then((d) => { if (d) this.lakes = d.lakes.map((l: { ring: [number, number][] }) => l.ring.map(([x, n]) => [x, -n] as [number, number])); }).catch(() => {});
    const zg = new THREE.BoxGeometry(0.55, 0.04, 3.4); this.zebra = inst(zg.toNonIndexed(), 8000);
    const pole = new THREE.CylinderGeometry(0.09, 0.11, 5.2, 6); pole.translate(0, 2.6, 0); const arm = new THREE.BoxGeometry(0.1, 0.1, 3.2); arm.translate(0, 5.0, 1.6);
    this.poles = inst(mergeGeometries([pole.toNonIndexed(), arm.toNonIndexed()])!, 1600);
    const shead = new THREE.BoxGeometry(0.36, 1.05, 0.3); shead.translate(0, 4.4, 3.05); this.heads = inst(shead.toNonIndexed(), 1600);
    const lamp = new THREE.SphereGeometry(0.13, 8, 6); lamp.translate(0, 0, 0); this.lamps = inst(lamp.toNonIndexed(), 1600);
    (this.lamps.material as THREE.ShaderMaterial).fragmentShader = COMMON_FRAG + 'varying vec3 vC; varying vec3 vN; varying vec3 vW; void main(){ gl_FragColor=vec4(fog(vC*(1.4+1.6*uLamps),vW,cameraPosition),1.); }';
    const zm = this.zebra.material as THREE.Material; zm.polygonOffset = true; zm.polygonOffsetFactor = -4; zm.polygonOffsetUnits = -16;   // above the road overlay, which is itself pulled forward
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
    if (i === undefined) { i = this.nodes.length; this.nodes.push({ x, z, out: [], sig: false, stop: false, xing: false }); this.key.set(k, i); }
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
      if (c.k === 'traffic_signals' || c.k === 'crossing') { this.nodes[i].xing = true; this.zebraDirty = true; }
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

  update(dt: number, wall: number, wx: Wx = {}) {
    const tempC = wx.tempC ?? -5;
    const pose = this.en.rig.pose, near = this.on && pose.dist < NEAR;
    this.en.post.mini = 1 - Math.min(1, Math.max(0, (pose.dist - 500) / 1300));   // the model-photo look, from about 1.8 km in
    U.uTrafficOn.value = near ? 0 : 1;                                       // 3D cars replace the painted traffic up close
    if (!near) { for (const im of [...Object.values(this.car), ...Object.values(this.fig), ...Object.values(this.tool), ...Object.values(this.crew), this.boatMesh, this.zebra, this.poles, this.heads, this.lamps]) im.count = 0; this.cars.length = 0; this.peds.length = 0; this.boats.length = 0; return; }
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
    if (this.cars.length > want + 10) this.trim(this.cars, (c) => { const E = this.edges[c.e]; return (E.ax - cx) ** 2 + (E.az - cz) ** 2; });   // leave a few at a time, farthest first
    const ahead = new Map<string, number[]>();                              // positions on each edge+direction+lane, for gaps
    for (const c of this.cars) { const k = `${c.e}:${c.dir}:${c.lane}`; (ahead.get(k) ?? ahead.set(k, []).get(k)!).push(c.s * c.dir); }
    for (let i = this.cars.length - 1; i >= 0; i--) {
      const c = this.cars[i], E = this.edges[c.e], endNode = c.dir === 1 ? E.b : E.a, left = c.dir === 1 ? E.len - c.s : c.s, nd = this.nodes[endNode];
      if (c.wait > 0) { c.wait -= dt; continue; }
      let target = c.vmax;
      const list = ahead.get(`${c.e}:${c.dir}:${c.lane}`) ?? [];
      for (const o of list) { const gap = o - c.s * c.dir; if (gap > 0.1 && gap < 9 + c.v * 1.2) target = Math.min(target, Math.max(0, (gap - 7) / 1.5)); }
      if (left < 24 && nd.sig && !this.green(nd, E, t)) target = Math.min(target, Math.max(0, (left - 11.5) / 1.5));   // stop line before the crosswalk (8 m back)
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
    // the season's chores and pastimes, from the weather and the calendar
    const month = d.getMonth(), date = d.getDate(), wkend = d.getDay() === 0 || d.getDay() === 6, day = hr >= 8 && hr < 19;
    const snowy = wx.wx === 'snow' || (wx.snowMmH ?? 0) > 0 || (wx.snowDepthM ?? 0) > 0.01;
    const leaves = (month === 8 && date >= 15) || month === 9 || (month === 10 && date <= 7);
    const resi = nearWalk.filter((e) => this.edges[e].c === 5), resKm = resi.reduce((a, e) => a + this.edges[e].len, 0) / 1000;
    const wantShovel = snowy && day ? Math.round(resKm * 1.4) : 0, wantRake = leaves && hr >= 10 && hr < 17 && !snowy ? Math.round(resKm * (wkend ? 1.2 : 0.4)) : 0;
    const summer = month >= 4 && month <= 8, runHours = (hr >= 6 && hr < 9) || (hr >= 17 && hr < 21);
    const pathKm = nearWalk.reduce((a, e) => a + this.edges[e].len, 0) / 1000;
    const wantRun = Math.round(pathKm * (runHours ? 0.5 : 0.12) * (summer ? 1 : tempC > -15 ? 0.25 : 0));
    let chores = 0, runners = 0; for (const p of this.peds) { if (p.mode === 4 || p.mode === 5) chores++; if (p.run) runners++; }
    for (let k = 0; k < 4 && resi.length && chores < wantShovel + wantRake; k++, chores++) {
      const e = resi[Math.floor(Math.random() * resi.length)], E = this.edges[e], side: 1 | -1 = Math.random() < 0.5 ? 1 : -1, [x, z, yaw] = this.pos(E, Math.random() * E.len, (E.hw + 5.5) * side, 1);
      const mode: 4 | 5 = wantShovel > 0 ? 4 : 5;
      this.peds.push({ ...this.spot(x, z, 0, 1), mode, x, z, ax: x, az: z, yaw: yaw + (side > 0 ? Math.PI / 2 : -Math.PI / 2) + (Math.random() - 0.5) * 0.8, dwell: 0 });
    }
    if (chores > wantShovel + wantRake + 6) { const i = this.peds.findIndex((p) => p.mode === 4 || p.mode === 5); if (i >= 0) this.peds.splice(i, 1); }
    for (let k = 0; k < 3 && runners < wantRun && nearWalk.length; k++, runners++) {
      const e = nearWalk[Math.floor(Math.random() * nearWalk.length)], E = this.edges[e];
      this.peds.push({ e, s: Math.random() * E.len, dir: Math.random() < 0.5 ? 1 : -1, side: Math.random() < 0.5 ? 1 : -1, v: 2.6 + Math.random() * 0.9, wait: 0, tx: NaN, tz: NaN, dwell: 0, x: 0, z: 0, mode: 0, ax: 0, az: 0, ph: Math.random() * 6, col: pick(SHIRT), pants: pick(PANTS), skin: pick(SKIN), hair: pick(HAIR), run: true });
    }
    // rowing on Wascana Lake: summer mornings and evenings, never on ice
    const rowing = summer && (wx.ice ?? 0) < 0.1 && ((hr >= 6 && hr < 9) || (hr >= 17 && hr < 20.5)) && tempC > 5;
    const lake = this.lakes.find((r) => r.some(([x, z]) => inR(x, z)));
    if (rowing && lake && this.boats.length < 5) {
      const [x, z] = this.inside(lake), [tx, tz] = this.inside(lake), crew = Math.random() < 0.5 ? 1 : 4;
      this.boats.push({ x, z, tx, tz, v: crew === 1 ? 2.6 : 3.6, crew, ph: Math.random() * 6, cols: Array.from({ length: crew }, () => pick(SHIRT)) });
    }
    if (!rowing || !lake) this.boats.length = 0;
    for (const b of this.boats) {
      const dx = b.tx - b.x, dz = b.tz - b.z, dd = Math.hypot(dx, dz); b.ph += dt * 3.2;
      if (dd < 8 && lake) { [b.tx, b.tz] = this.inside(lake); continue; }
      const surge = 0.75 + 0.35 * Math.max(0, Math.sin(b.ph)); b.x += (dx / dd) * b.v * surge * dt; b.z += (dz / dd) * b.v * surge * dt;
    }
    let tries = 0;
    while (this.peds.length < wantPeds && nearWalk.length && tries++ < 200) {
      const roll = Math.random() * (pw * WALK[hi] + kidsWant + skaters.length * 12 + swimmers.length * 25 + 1e-6);
      if (roll < kidsWant && openPlay.length) { const g = openPlay[Math.floor(Math.random() * openPlay.length)]; this.peds.push(this.spot(g.x, g.z, g.r, 1)); continue; }
      if (roll < kidsWant + skaters.length * 12 && skaters.length) { const r = skaters[Math.floor(Math.random() * skaters.length)]; this.peds.push(this.spot(r.x, r.z, 14, 2)); continue; }
      if (roll < kidsWant + skaters.length * 12 + swimmers.length * 25 && swimmers.length) { const p = swimmers[Math.floor(Math.random() * swimmers.length)]; this.peds.push(this.spot(p.x, p.z, 10, 3)); continue; }
      const e = nearWalk[Math.floor(Math.random() * nearWalk.length)], E = this.edges[e], s = Math.random() * E.len;
      const ds = this.dest.filter((q) => Math.hypot(q.x - E.ax, q.z - E.az) < 450), tgt = ds.length ? ds[Math.floor(Math.random() * ds.length)] : null;
      this.peds.push({ e, s, dir: Math.random() < 0.5 ? 1 : -1, side: Math.random() < 0.5 ? 1 : -1, v: 1.1 + Math.random() * 0.5, wait: 0, tx: tgt?.x ?? NaN, tz: tgt?.z ?? NaN, dwell: 0, x: 0, z: 0, mode: 0, ax: 0, az: 0, ph: Math.random() * 6, col: pick(SHIRT), pants: pick(PANTS), skin: pick(SKIN), hair: pick(HAIR) });
    }
    if (this.peds.length > wantPeds + 15) this.trim(this.peds, (p) => { if (p.mode) return (p.x - cx) ** 2 + (p.z - cz) ** 2; const E = this.edges[p.e]; return (E.ax - cx) ** 2 + (E.az - cz) ** 2; });
    for (let i = this.peds.length - 1; i >= 0; i--) {
      const p = this.peds[i]; p.ph += dt * (p.mode === 2 ? 1.6 : 6);
      if (p.mode) {                                                          // play, skate, swim around a spot
        if (p.mode === 4 || p.mode === 5) { p.dwell += dt; if (p.dwell > 400 + Math.random() * 600) this.peds.splice(i, 1); continue; }   // shovel or rake a while, then go in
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
  /** remove up to two agents a frame, the farthest from the camera, so a falling count never empties a street at once */
  private trim<T>(a: T[], d2: (x: T) => number) {
    for (let k = 0; k < 2 && a.length; k++) { let fi = 0, fd = -1; for (let i = 0; i < a.length; i++) { const v = d2(a[i]); if (v > fd) { fd = v; fi = i; } } a.splice(fi, 1); }
  }
  private inside(ring: [number, number][]): [number, number] {
    let x0 = Infinity, x1 = -Infinity, z0 = Infinity, z1 = -Infinity; for (const [x, z] of ring) { x0 = Math.min(x0, x); x1 = Math.max(x1, x); z0 = Math.min(z0, z); z1 = Math.max(z1, z); }
    for (let k = 0; k < 60; k++) {
      const x = x0 + Math.random() * (x1 - x0), z = z0 + Math.random() * (z1 - z0); let c = false;
      for (let i = 0, j = ring.length - 1; i < ring.length; j = i++) { const [xi, zi] = ring[i], [xj, zj] = ring[j]; if ((zi > z) !== (zj > z) && x < ((xj - xi) * (z - zi)) / (zj - zi) + xi) c = !c; }
      if (c) return [x, z];
    }
    return [(x0 + x1) / 2, (z0 + z1) / 2];
  }
  private spot(x: number, z: number, r: number, mode: 1 | 2 | 3 | 4 | 5): Ped {
    return { e: 0, s: 0, dir: 1, side: 1, v: 0, wait: 0, tx: x, tz: z, dwell: Math.random() * 3, x: x + (Math.random() - 0.5) * r, z: z + (Math.random() - 0.5) * r, mode, ax: x, az: z, ph: Math.random() * 25, col: pick(SHIRT), pants: pick(PANTS), skin: pick(SKIN), hair: pick(HAIR) };
  }
  private draw(t: number) {
    const h = (x: number, z: number) => this.en.city.height(x, z), up = THREE.Object3D.DEFAULT_UP;
    const put = (im: THREE.InstancedMesh, i: number, col: number) => { im.setMatrixAt(i, this.m); im.setColorAt(i, this.col.setHex(col)); };
    let n = 0;
    for (const c of this.cars) {
      const E = this.edges[c.e], off = E.one ? (c.lane + 0.5 - E.lanes / 2) * 3.4 : (c.lane + 0.5) * 3.4, [x, z, yaw] = this.pos(E, c.s, off, c.dir);
      this.p.set(x, h(x, z), z); this.q.setFromAxisAngle(up, yaw - Math.PI / 2); this.m.compose(this.p, this.q, this.sc);
      put(this.car.body, n, c.col); put(this.car.glass, n, 0x1d2430); put(this.car.wheels, n, 0x141414); n++;
    }
    for (const im of Object.values(this.car)) { im.count = n; im.instanceMatrix.needsUpdate = true; im.instanceColor!.needsUpdate = true; }
    n = 0;
    const hip = new THREE.Matrix4(), swing = new THREE.Matrix4(), base = new THREE.Matrix4(), tn = [0, 0];
    for (const p of this.peds) {
      let x = p.x, z = p.z, yaw = 0; const kid = p.mode === 1 && Math.sin(p.ph * 0.07) > -0.3;
      if (!p.mode) { const E = this.edges[p.e], off = E.c <= 5 ? (E.hw + 2.6) * p.side : 0.6 * p.side; [x, z, yaw] = this.pos(E, Math.min(E.len, Math.max(0, p.s)), off, p.dir); }   // side of travel, so it holds across segments stored either way
      else if (p.mode === 2) yaw = p.ph * 0.25 + Math.PI;                       // skaters face along their loop
      if (p.mode === 4 || p.mode === 5) yaw = p.yaw ?? 0;
      const chore = p.mode === 4 || p.mode === 5, walking = !chore && !(p.wait > 0 || p.dwell > 0) && p.mode !== 3;
      const sw = walking ? Math.sin(p.ph * (p.run ? 1.5 : 1)) * (p.run ? 0.8 : p.mode === 2 ? 0.25 : 0.45) : 0, s = kid ? 0.6 : 1;
      this.p.set(x, h(x, z) + (p.mode === 3 ? -1.15 : 0), z); this.q.setFromAxisAngle(up, yaw); this.sc.set(s, s, s); base.compose(this.p, this.q, this.sc); this.sc.set(1, 1, 1);
      hip.makeTranslation(-0.09, 0.8, 0); swing.makeRotationX(sw); this.m.multiplyMatrices(base, hip).multiply(swing); put(this.fig.legL, n, p.pants);
      hip.makeTranslation(0.09, 0.8, 0); swing.makeRotationX(-sw); this.m.multiplyMatrices(base, hip).multiply(swing); put(this.fig.legR, n, p.pants);
      if (chore) {                                                            // bend into the stroke, tool in hand
        const st = 0.25 + 0.25 * Math.sin(p.ph * (p.mode === 4 ? 0.7 : 0.5)); swing.makeRotationX(st * 0.6); this.m.multiplyMatrices(base, swing);
        put(this.fig.top, n, p.col); put(this.fig.head, n, p.skin); put(this.fig.hair, n, p.hair);
        hip.makeTranslation(0.24, 1.05, 0.22); swing.makeRotationX(-0.75 - st); this.m.multiplyMatrices(base, hip).multiply(swing); put(this.tool[p.mode === 4 ? 'shovel' : 'rake'], tn[p.mode === 4 ? 0 : 1]++, p.mode === 4 ? 0x2f5fa8 : 0x8a5a2b);
      } else { this.m.copy(base); put(this.fig.top, n, p.col); put(this.fig.head, n, p.skin); put(this.fig.hair, n, p.hair); }
      n++;
    }
    this.tool.shovel.count = tn[0]; this.tool.rake.count = tn[1];
    for (const im of Object.values(this.tool)) { im.instanceMatrix.needsUpdate = true; im.instanceColor!.needsUpdate = true; }
    let bn = 0, cn = 0;
    for (const b of this.boats) {                                             // shells and their crews, rowing in time
      const yaw = Math.atan2(b.tx - b.x, b.tz - b.z), len = b.crew === 1 ? 8 : 12, y = h(b.x, b.z) + 0.15;
      this.p.set(b.x, y, b.z); this.q.setFromAxisAngle(up, yaw); this.sc.set(1, 1, len); this.m.compose(this.p, this.q, this.sc); this.sc.set(1, 1, 1); put(this.boatMesh, bn++, 0xf2f2ee);
      for (let r = 0; r < b.crew; r++) {
        const o = (r - (b.crew - 1) / 2) * 1.5, lean = Math.sin(b.ph) * 0.45, cx = b.x + Math.sin(yaw) * o, cz = b.z + Math.cos(yaw) * o;
        this.p.set(cx, y - 0.65, cz); this.q.setFromAxisAngle(up, yaw + Math.PI); base.compose(this.p, this.q, this.sc); swing.makeRotationX(lean); this.m.multiplyMatrices(base, swing);
        put(this.crew.top, cn, b.cols[r]); put(this.crew.head, cn, 0xe0ac84); cn++;
      }
    }
    this.boatMesh.count = bn; this.crew.top.count = this.crew.head.count = cn;
    for (const im of [this.boatMesh, ...Object.values(this.crew)]) { im.instanceMatrix.needsUpdate = true; im.instanceColor!.needsUpdate = true; }
    for (const im of Object.values(this.fig)) { im.count = n; im.instanceMatrix.needsUpdate = true; im.instanceColor!.needsUpdate = true; }
    if (this.zebraDirty && this.en.city.heightData) {                         // crosswalks: bars along the street, spaced across it
      this.xings.length = 0; this.signals.length = 0;                       // rebuilt from every loaded crossing, so approaches in later tiles count
      const drv = (i: number) => this.nodes[i].out.filter((e) => this.edges[e].c <= 5);
      // OSM puts a signal on the junction or on each approach a few metres short of it: find the junction (3+ streets) within 30 m
      const junction = (i: number): number => {
        if (drv(i).length >= 3) return i;
        const seen = new Set([i]); let front = [{ n: i, d: 0 }];
        while (front.length) { const nx: { n: number; d: number }[] = [];
          for (const f of front) for (const e of drv(f.n)) { const E = this.edges[e], o = E.a === f.n ? E.b : E.a, d = f.d + E.len; if (d > 30 || seen.has(o)) continue; if (drv(o).length >= 3) return o; seen.add(o); nx.push({ n: o, d }); }
          front = nx; }
        return -1;
      };
      const sigJ = new Set<number>();
      for (let i = 0; i < this.nodes.length; i++) if (this.nodes[i].sig) { const j = junction(i); if (j >= 0) sigJ.add(j); }
      for (let i = 0; i < this.nodes.length; i++) if (this.nodes[i].sig && !sigJ.has(i) && junction(i) >= 0) this.nodes[i].sig = false;   // traffic stops at the junction, not at the tag
      for (const j of sigJ) {
        const nd = this.nodes[j];
        nd.sig = true;
        for (const ei of drv(j)) {
          const E = this.edges[ei]; if (E.len < 6) continue;
          if ((E.one === 1 && E.b !== j) || (E.one === -1 && E.a !== j)) { /* one-way leaving the junction: a crosswalk, no signal */ }
          const away = E.a === j ? 1 : -1, ux = ((E.bx - E.ax) / E.len) * away, uz = ((E.bz - E.az) / E.len) * away, w = (E.one ? E.lanes * 3.4 : E.hw * 2) + 1;
          this.xings.push({ x: nd.x + ux * 8, z: nd.z + uz * 8, ux, uz, w });
          const incoming = !((E.one === 1 && E.b !== j) || (E.one === -1 && E.a !== j));
          if (incoming) {                                                    // on the right of traffic arriving (travelling -u), arm over its lanes
            const side = E.hw + 1.4;
            this.signals.push({ x: nd.x + ux * 11 + uz * side, z: nd.z + uz * 11 - ux * side, yaw: Math.atan2(-uz, ux), node: j, edge: ei });
          }
        }
      }
      for (let i = 0; i < this.nodes.length; i++) {                         // marked crossings away from signalled junctions: one band
        const nd = this.nodes[i]; if (!nd.xing || sigJ.has(i)) continue;
        let nearSig = false; for (const j of sigJ) { const J = this.nodes[j]; if ((J.x - nd.x) ** 2 + (J.z - nd.z) ** 2 < 30 * 30) { nearSig = true; break; } }
        if (nearSig) continue;
        const e0 = drv(i)[0]; if (e0 === undefined) continue; const E = this.edges[e0], away = E.a === i ? 1 : -1;
        this.xings.push({ x: nd.x, z: nd.z, ux: ((E.bx - E.ax) / E.len) * away, uz: ((E.bz - E.az) / E.len) * away, w: (E.one ? E.lanes * 3.4 : E.hw * 2) + 1 });
      }
      let k = 0;
      for (const c of this.xings) {
        const bars = Math.max(3, Math.floor(c.w / 0.9)), yaw = Math.atan2(c.ux, c.uz);
        for (let b = 0; b < bars && k < 8000; b++) {
          const o = (b + 0.5 - bars / 2) * 0.9, x = c.x - c.uz * o, z = c.z + c.ux * o;
          this.p.set(x, h(x, z) + 0.12, z); this.q.setFromAxisAngle(up, yaw); this.m.compose(this.p, this.q, this.sc); put(this.zebra, k++, 0xffffff);
        }
      }
      this.zebraN = k; this.zebraDirty = false; this.zebra.instanceMatrix.needsUpdate = true; this.zebra.instanceColor!.needsUpdate = true;
    }
    this.zebra.count = this.zebraN;
    let sn = 0; const ln = new THREE.Matrix4();
    for (const sg of this.signals) {                                        // pole and head fixed; the lit lamp follows the phase the cars obey
      if (sn >= 1600) break;
      const nd = this.nodes[sg.node], E = this.edges[sg.edge], go = this.green(nd, E, t), left = 30 - ((t + (nd.x * 0.37 + nd.z * 0.23)) % 30);
      const col = go ? (left < 3 ? 0xffb21e : 0x2ee66b) : 0xff3a2e, dy = col === 0x2ee66b ? -0.32 : col === 0xffb21e ? 0 : 0.32;
      this.p.set(sg.x, h(sg.x, sg.z), sg.z); this.q.setFromAxisAngle(up, sg.yaw); this.m.compose(this.p, this.q, this.sc);
      put(this.poles, sn, 0x3a3d42); put(this.heads, sn, 0x1d1f22);
      ln.makeTranslation(0.18, 4.4 + dy, 3.05); this.m.multiply(ln); put(this.lamps, sn, col); sn++;
    }
    for (const im of [this.poles, this.heads, this.lamps]) { im.count = sn; im.instanceMatrix.needsUpdate = true; im.instanceColor!.needsUpdate = true; }
    void t;
  }
}
