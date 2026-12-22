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
type Node = { x: number; z: number; out: number[]; sig: boolean; stop: boolean; xing: boolean; res?: Car | null; resT?: number };
type Car = { e: number; s: number; dir: 1 | -1; lane: number; v: number; vmax: number; wait: number; col: number; nx: number; rn?: number; bw?: number; lo?: number; rt?: [number, 1 | -1, number][] };
type Ped = { e: number; s: number; dir: 1 | -1; side: 1 | -1; v: number; wait: number; tx: number; tz: number; dwell: number; x: number; z: number; mode: 0 | 1 | 2 | 3 | 4 | 5; ax: number; az: number; ph: number; col: number; pants: number; skin: number; hair: number; run?: boolean; yaw?: number; nx?: number; cl?: number; bt?: number };
type Boat = { x: number; z: number; tx: number; tz: number; v: number; crew: number; ph: number; cols: number[] };
type Unit = { kind: 'police' | 'ems' | 'fire'; path: number[]; pi: number; s: number; state: 'go' | 'on' | 'back'; until: number; inc: number; x: number; z: number; yaw: number; v: number; wait: number };
type Inc = { id: number; kind: string; label: string; x: number; z: number; node: number; t0: number; until: number; crash?: [number, number, number][] };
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
  private pedPts: number[] = []; blk = ''; fleet?: { tracks: { values(): Iterable<{ kind: string; x: number; z: number; hd: number }> } };
  private boats: Boat[] = []; private lakes: [number, number][][] = []; private tool: Record<'shovel' | 'rake', THREE.InstancedMesh>; private boatMesh: THREE.InstancedMesh; private crew: Record<'top' | 'head', THREE.InstancedMesh>;
  private poles!: THREE.InstancedMesh; private heads!: THREE.InstancedMesh; private lamps!: THREE.InstancedMesh; private signals: { x: number; z: number; yaw: number; node: number; edge: number }[] = [];
  private incs: Inc[] = []; private units: Unit[] = []; private stations: { kind: string; x: number; z: number }[] = []; private crimeCells: number[][] = []; private crimeCats: string[] = []; private incId = 0; private lastRoll = 0;
  private van!: THREE.InstancedMesh; private truck!: THREE.InstancedMesh; private smoke!: THREE.InstancedMesh; private note!: HTMLDivElement; private demo!: HTMLButtonElement;
  private furn: Record<'stop' | 'bench' | 'planter' | 'green', THREE.InstancedMesh>; private furnDirty = false;
  private zebra: THREE.InstancedMesh; private zebraN = 0; private zebraDirty = false; private xings: { x: number; z: number; ux: number; uz: number; w: number }[] = [];
  private m = new THREE.Matrix4(); private q = new THREE.Quaternion(); private p = new THREE.Vector3(); private sc = new THREE.Vector3(1, 1, 1); private col = new THREE.Color();
  on = true;

  constructor(private en: Engine) {
    const inst = (g: THREE.BufferGeometry, n: number, gloss = 0) => { const im = new THREE.InstancedMesh(g, mat(gloss), n); im.count = 0; im.frustumCulled = false; im.instanceColor = new THREE.InstancedBufferAttribute(new Float32Array(n * 3), 3); en.scene.add(im); return im; };
    const cp = carParts(), fp = figureParts();
    this.car = { body: inst(cp.body, MAX_CARS, 1), glass: inst(cp.glass, MAX_CARS, 1), wheels: inst(cp.wheels, MAX_CARS) };
    this.fig = { legL: inst(fp.leg, MAX_PEDS), legR: inst(fp.leg, MAX_PEDS), top: inst(fp.top, MAX_PEDS), head: inst(fp.head, MAX_PEDS), hair: inst(fp.hair, MAX_PEDS) };
    const handle = () => { const c = new THREE.CylinderGeometry(0.02, 0.02, 1.2, 4); c.translate(0, -0.6, 0); return c.toNonIndexed(); };
    const blade = new THREE.BoxGeometry(0.5, 0.05, 0.46); blade.translate(0, -1.2, 0.1); const head = new THREE.BoxGeometry(0.55, 0.05, 0.06); head.translate(0, -1.2, 0.03);
    this.tool = { shovel: inst(mergeGeometries([handle(), blade.toNonIndexed()])!, 300), rake: inst(mergeGeometries([handle(), head.toNonIndexed()])!, 300) };
    const shell = new THREE.CylinderGeometry(0.22, 0.22, 1, 8); shell.rotateX(Math.PI / 2); shell.scale(1, 0.5, 1); this.boatMesh = inst(shell.toNonIndexed(), 40, 1);
    this.crew = { top: inst(fp.top, 200), head: inst(fp.head, 200) };
    fetch('/city/water.json').then((r) => (r.ok ? r.json() : null)).then((d) => { if (d) this.lakes = d.lakes.map((l: { ring: [number, number][] }) => l.ring.map(([x, n]) => [x, -n] as [number, number])); }).catch(() => {});
    // street furniture: a sign at every real bus stop (GTFS); benches and planters along pedestrian malls
    const sp = new THREE.CylinderGeometry(0.05, 0.05, 2.7, 5); sp.translate(0, 1.35, 0); const plate = new THREE.BoxGeometry(0.06, 0.5, 0.42); plate.translate(0, 2.45, 0);
    const seat = new THREE.BoxGeometry(1.8, 0.08, 0.5); seat.translate(0, 0.46, 0); const backr = new THREE.BoxGeometry(1.8, 0.4, 0.06); backr.translate(0, 0.72, -0.22); const legs = new THREE.BoxGeometry(1.6, 0.42, 0.4); legs.translate(0, 0.21, 0); legs.scale(1, 1, 0.3);
    const box = new THREE.BoxGeometry(1.2, 0.6, 1.2); box.translate(0, 0.3, 0); const bush = new THREE.SphereGeometry(0.62, 7, 5); bush.scale(1, 0.7, 1); bush.translate(0, 0.75, 0);
    this.furn = { stop: inst(mergeGeometries([sp.toNonIndexed(), plate.toNonIndexed()])!, 1500), bench: inst(mergeGeometries([seat.toNonIndexed(), backr.toNonIndexed(), legs.toNonIndexed()])!, 600), planter: inst(box.toNonIndexed(), 600), green: inst(bush.toNonIndexed(), 600) };
    const zg = new THREE.BoxGeometry(0.55, 0.04, 3.4); this.zebra = inst(zg.toNonIndexed(), 8000);
    const pole = new THREE.CylinderGeometry(0.09, 0.11, 5.2, 6); pole.translate(0, 2.6, 0); const arm = new THREE.BoxGeometry(0.1, 0.1, 3.2); arm.translate(0, 5.0, 1.6);
    this.poles = inst(mergeGeometries([pole.toNonIndexed(), arm.toNonIndexed()])!, 1600);
    const shead = new THREE.BoxGeometry(0.36, 1.05, 0.3); shead.translate(0, 4.4, 3.05); this.heads = inst(shead.toNonIndexed(), 1600);
    const lamp = new THREE.SphereGeometry(0.13, 8, 6); lamp.translate(0, 0, 0); this.lamps = inst(lamp.toNonIndexed(), 1600);
    (this.lamps.material as THREE.ShaderMaterial).fragmentShader = COMMON_FRAG + 'varying vec3 vC; varying vec3 vN; varying vec3 vW; void main(){ gl_FragColor=vec4(fog(vC*(1.4+1.6*uLamps),vW,cameraPosition),1.); }';
    const vg = new THREE.BoxGeometry(5.8, 2.4, 2.2); vg.translate(0, 1.45, 0); this.van = inst(mergeGeometries([vg.toNonIndexed(), cp.wheels.clone()])!, 20, 1);
    const tg = new THREE.BoxGeometry(9.5, 2.9, 2.5); tg.translate(0, 1.75, 0); this.truck = inst(mergeGeometries([tg.toNonIndexed(), cp.wheels.clone()])!, 20, 1);
    const sm = new THREE.SphereGeometry(1, 7, 5); this.smoke = inst(sm.toNonIndexed(), 400);
    fetch('/city/stations.json').then((r) => (r.ok ? r.json() : null)).then((d) => { if (d) this.stations = d.stations.map((q: { kind: string; x: number; n: number }) => ({ kind: q.kind, x: q.x, z: -q.n })); }).catch(() => {});
    fetch('/city/crime.json').then((r) => (r.ok ? r.json() : null)).then((d) => { if (d) { this.crimeCells = d.cells; this.crimeCats = d.categories; } }).catch(() => {});
    this.note = document.createElement('div'); Object.assign(this.note.style, { position: 'fixed', right: '18px', bottom: '64px', maxWidth: '320px', padding: '8px 12px', borderRadius: '10px', background: 'rgba(24,26,30,.86)', color: '#f2efe8', font: '13px/1.35 system-ui, sans-serif', display: 'none', zIndex: '20' });
    this.demo = document.createElement('button'); this.demo.textContent = 'Simulate an incident here';
    Object.assign(this.demo.style, { position: 'fixed', right: '18px', bottom: '22px', padding: '7px 12px', borderRadius: '999px', border: '0', background: 'rgba(24,26,30,.86)', color: '#f2efe8', font: '13px system-ui, sans-serif', cursor: 'pointer', display: 'none', zIndex: '20' });
    this.demo.onclick = () => this.incident(undefined, this.en.rig.pose.x, this.en.rig.pose.z, true);
    document.body.append(this.note, this.demo);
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
    this.furnDirty = true;
  }

  /** green for travel along the x axis on even half-minutes, along z on odd (each signal offset by its position) */
  private green(nd: Node, e: Edge, t: number) {
    const ax = Math.abs(e.bx - e.ax) > Math.abs(e.bz - e.az), phase = Math.floor((t + (nd.x * 0.37 + nd.z * 0.23)) / 30) % 2;
    return (phase === 0) === ax;
  }
  /** a footpath drawn along a street inside its modelled width (a sidewalk mapped twice): people use the street's own sidewalk */
  private dup = new Map<number, boolean>();
  private inRoad(e: number, drive: number[]) {
    const E = this.edges[e]; if (E.c !== 8) return false; const got = this.dup.get(e); if (got !== undefined) return got;
    const mx = (E.ax + E.bx) / 2, mz = (E.az + E.bz) / 2, ux = (E.bx - E.ax) / (E.len || 1), uz = (E.bz - E.az) / (E.len || 1); let r = false;
    for (const d of drive) { const D = this.edges[d]; if (D.c > 5) continue; const dx = D.bx - D.ax, dz = D.bz - D.az, L = D.len || 1;
      if (Math.abs((dx * ux + dz * uz) / L) < 0.85) continue; const t = Math.max(0, Math.min(1, ((mx - D.ax) * dx + (mz - D.az) * dz) / (L * L)));
      if (Math.hypot(D.ax + dx * t - mx, D.az + dz * t - mz) < D.hw + 2.2) { r = true; break; } }
    this.dup.set(e, r); return r;
  }
  private laneOff(E: Edge, lane: number) { return E.one ? (E.lanes / 2 - lane - 0.5) * 3.4 : (Math.max(1, Math.floor(E.lanes / 2)) - lane - 0.5) * 3.4; }   // lane 0 is the kerb lane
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
    this.en.post.mini = U.uMini.value = 1 - Math.min(1, Math.max(0, (pose.dist - 500) / 1300));   // the model-photo look, from about 1.8 km in
    U.uTrafficOn.value = near ? 0 : 1;                                       // 3D cars replace the painted traffic up close
    if (!near) { for (const im of Object.values(this.furn)) im.visible = false; for (const im of [...Object.values(this.car), ...Object.values(this.fig), ...Object.values(this.tool), ...Object.values(this.crew), this.boatMesh, this.zebra, this.poles, this.heads, this.lamps, this.van, this.truck, this.smoke]) im.count = 0; this.cars.length = 0; this.peds.length = 0; this.boats.length = 0; this.van.count = this.truck.count = this.smoke.count = 0; this.demo.style.display = 'none'; return; }
    dt = Math.min(dt, 0.1); this.load(pose.x, pose.z);
    const t = performance.now() / 1000, d = new Date(wall), hr = Number(new Intl.DateTimeFormat('en-CA', { timeZone: 'America/Regina', hour: 'numeric', hourCycle: 'h23' }).format(d)) + d.getMinutes() / 60, hi = Math.floor(hr) % 24;
    const cx = pose.x, cz = pose.z, R2 = RADIUS * RADIUS, inR = (x: number, z: number) => (x - cx) ** 2 + (z - cz) ** 2 < R2;
    const cold = Math.max(0.35, Math.min(1, 1 + Math.min(0, tempC) / 40)), dark = U.uLamps.value > 0.5 ? 0.6 : 1;   // fewer people out in deep cold and after dark

    // cars: as many on each nearby street as its daily count gives for this hour (density = flow / speed)
    const nearDrive = this.drive.filter((e) => { const E = this.edges[e]; return inR((E.ax + E.bx) / 2, (E.az + E.bz) / 2); });
    let want = 0; for (const e of nearDrive) { const E = this.edges[e]; want += ((E.adt * HOURLY[hi]) / 100 / (E.v * 3.6)) * (E.len / 1000); }
    want = Math.min(MAX_CARS, Math.round(want));
    for (let tries = 0; this.cars.length < want && nearDrive.length && tries < 400; tries++) {
      let e = nearDrive[Math.floor(Math.random() * nearDrive.length)], E = this.edges[e];
      if (Math.random() * 30000 > E.adt + 300) continue;                    // busier streets get more cars
      const s0 = Math.random() * E.len; if (this.cars.some((o) => o.e === e && Math.abs(o.s - s0) < 12)) continue;   // never appear on top of another car
      const dir: 1 | -1 = E.one === -1 ? -1 : E.one === 1 ? 1 : Math.random() < 0.5 ? 1 : -1;
      this.cars.push({ e, s: s0, dir, lane: Math.floor(Math.random() * Math.max(1, E.one ? E.lanes : Math.floor(E.lanes / 2))), v: E.v * 0.8, vmax: E.v * (0.9 + Math.random() * 0.2), wait: 0, col: CAR_COLS[Math.floor(Math.random() * CAR_COLS.length)], nx: -1 });
      void e;
    }
    if (this.cars.length > want + 10) this.trim(this.cars, (c) => { const E = this.edges[c.e]; return (E.ax - cx) ** 2 + (E.az - cz) ** 2; });   // leave a few at a time, farthest first
    // Cars follow along their route: each knows its next street, and keeps its distance from the car ahead in its lane on
    // this street and on the next. Junctions without signals take one car at a time; at signals the phase separates them.
    // Buses (live feed) and people are not on the street graph, so cars also look ahead in world space for those.
    const G = 12, grid = new Map<number, number[]>(), ob: { x: number; z: number; fx: number; fz: number; len: number; w: number; car: number; v: number; c?: Car }[] = [];
    const add = (o: (typeof ob)[number]) => { const k = Math.floor(o.x / G) * 65536 + Math.floor(o.z / G); (grid.get(k) ?? grid.set(k, []).get(k)!).push(ob.length); ob.push(o); };
    for (let i = 0; i < this.cars.length; i++) { const c = this.cars[i], E = this.edges[c.e], [x, z, yaw] = this.pos(E, c.s, this.laneOff(E, c.lane), c.dir); add({ x, z, fx: Math.sin(yaw), fz: Math.cos(yaw), len: 2.3, w: 1, car: i, v: c.v, c }); }
    for (const tk of this.fleet?.tracks.values() ?? []) if (tk.kind === 'bus' && inR(tk.x, tk.z)) { const a = (tk.hd * Math.PI) / 180; add({ x: tk.x, z: tk.z, fx: Math.sin(a), fz: -Math.cos(a), len: 6, w: 1.3, car: -1, v: 5 }); }
    for (let i = 0; i < this.pedPts.length; i += 2) add({ x: this.pedPts[i], z: this.pedPts[i + 1], fx: 0, fz: 0, len: 0.3, w: 0.5, car: -2, v: 0 });
    const offGraph = (i: number, look: number) => {                           // nearest bus or person in this car's path, bumper to bumper
      const me = ob[i]; let g = Infinity; const cx0 = Math.floor(me.x / G), cz0 = Math.floor(me.z / G), r = Math.ceil((look + 8) / G);
      for (let ix = cx0 - r; ix <= cx0 + r; ix++) for (let iz = cz0 - r; iz <= cz0 + r; iz++) for (const j of grid.get(ix * 65536 + iz) ?? []) {
        const o = ob[j]; if (o.car >= 0) continue;
        if (o.car === -1 && me.fx * o.fx + me.fz * o.fz < -0.5) continue;    // an oncoming bus keeps to its own side
        const dx = o.x - me.x, dz = o.z - me.z, al = dx * me.fx + dz * me.fz; if (al <= 0 || Math.abs(dx * me.fz - dz * me.fx) > 1.3 + o.w) continue;
        const gap = al - me.len - o.len; if (gap < look && gap < g) { g = gap; this.blk = o.car === -1 ? 'bus' : 'ped'; }
      }
      return g;
    };
    const lanes = (E: Edge) => Math.max(1, E.one ? E.lanes : Math.floor(E.lanes / 2));
    const byLane = new Map<string, Car[]>(), order = new Map<Car, number>();
    for (let i = 0; i < this.cars.length; i++) { const c = this.cars[i], k = `${c.e}:${c.dir}:${c.lane}`; (byLane.get(k) ?? byLane.set(k, []).get(k)!).push(c); order.set(c, i); }
    const plan = (c: Car) => {                                               // the route ahead, street by street, about 45 m of it
      const rt = (c.rt ??= []); let pe = rt.length ? rt[rt.length - 1][0] : c.e, pd = rt.length ? rt[rt.length - 1][1] : c.dir, pl = rt.length ? rt[rt.length - 1][2] : c.lane;
      let tot = rt.reduce((a, r) => a + this.edges[r[0]].len, 0);
      while (tot < 45 && rt.length < 12) {
        const P = this.edges[pe], endNode = pd === 1 ? P.b : P.a, n2 = this.next(endNode, pe, this.drive, true), N2 = n2 >= 0 ? this.edges[n2] : null;
        if (!N2 || (N2.one === 1 && N2.a !== endNode) || (N2.one === -1 && N2.b !== endNode) || !inR(this.nodes[endNode].x, this.nodes[endNode].z)) break;
        const d: 1 | -1 = N2.a === endNode ? 1 : -1, l = Math.min(pl, lanes(N2) - 1); rt.push([n2, d, l]); pe = n2; pd = d; pl = l; tot += N2.len;
      }
      c.nx = rt.length ? rt[0][0] : -2;
    };
    const claims = new Map<string, [Car, number][]>();                     // cars within 30 m of a junction, by the lane they will enter
    for (const c of this.cars) { plan(c); const E = this.edges[c.e], left = c.dir === 1 ? E.len - c.s : c.s; if (left < 30 && c.rt?.length) { const [re, rd, rl] = c.rt[0], k = `${re}:${rd}:${rl}`; (claims.get(k) ?? claims.set(k, []).get(k)!).push([c, left]); } }
    for (let i = this.cars.length - 1; i >= 0; i--) {
      const c = this.cars[i], E = this.edges[c.e], endNode = c.dir === 1 ? E.b : E.a, left = c.dir === 1 ? E.len - c.s : c.s, nd = this.nodes[endNode];
      const look = 8 + c.v * 1.6; let gap = Infinity; this.blk = '';
      for (const o of byLane.get(`${c.e}:${c.dir}:${c.lane}`) ?? []) {      // ahead in my lane on this street (ties: the earlier car leads)
        if (o === c) continue; const pr = (o.s - c.s) * c.dir; if (pr > 0 || (pr === 0 && order.get(o)! < order.get(c)!)) { if (pr < gap) { gap = pr; this.blk = 'car'; } }
      }
      let N2: Edge | null = null, d2: 1 | -1 = 1, l2 = 0;
      if (c.rt?.length) { N2 = this.edges[c.rt[0][0]]; d2 = c.rt[0][1]; l2 = c.rt[0][2]; }
      { let base = left; for (const [re, rd, rl] of c.rt ?? []) {             // and along the route ahead, across short segments and junctions
        if (base > look + 5) break; const M = this.edges[re];
        for (const o of byLane.get(`${re}:${rd}:${rl}`) ?? []) { if (o === c) continue; const pr = base + (rd === 1 ? o.s : M.len - o.s); if (pr < gap) { gap = pr; this.blk = 'car'; } }
        base += M.len; } }
      if (c.rt?.length && left < 30) for (const [o, ol] of claims.get(`${c.rt[0][0]}:${c.rt[0][1]}:${c.rt[0][2]}`) ?? []) {   // merging: the car nearer the junction goes first
        if (o === c || (o.e === c.e && o.dir === c.dir && o.lane === c.lane)) continue; const pr = left - ol; if ((pr > 0 || (pr === 0 && order.get(o)! < order.get(c)!)) && pr - 4 < gap) { gap = pr - 4; this.blk = 'merge'; } }
      gap -= 4.6;                                                            // bumper to bumper
      const og = offGraph(i, look); if (og < gap) gap = og; (c as any).blk = this.blk;
      if (c.wait > 0) { c.wait -= dt; continue; }
      c.bw = gap < 3 && c.v < 0.3 && this.blk !== 'ped' ? (c.bw ?? 0) + dt : 0;  // stuck behind something: move over a lane if one is free
      if (c.bw > 3 && lanes(E) > 1) { for (const nl of [c.lane - 1, c.lane + 1]) { if (nl < 0 || nl >= lanes(E)) continue;
        if ((byLane.get(`${c.e}:${c.dir}:${nl}`) ?? []).some((o) => Math.abs(o.s - c.s) < 10)) continue;
        { const L = byLane.get(`${c.e}:${c.dir}:${c.lane}`); if (L) L.splice(L.indexOf(c), 1); } c.lane = nl; c.rt = undefined; c.bw = 0; (byLane.get(`${c.e}:${c.dir}:${nl}`) ?? byLane.set(`${c.e}:${c.dir}:${nl}`, []).get(`${c.e}:${c.dir}:${nl}`)!).push(c); break; } }
      let target = c.vmax;
      if (gap < look) target = Math.min(target, Math.max(0, (gap - 2) / 1.4));            // keep 2 m, about 1.4 s behind
      if (left < 24 && left > 9.5 && nd.sig && !this.green(nd, E, t)) target = Math.min(target, Math.max(0, (left - 11.5) / 1.5));   // stop at the line; past it, clear the junction
      const box = !nd.sig && nd.out.filter((e) => this.edges[e].c <= 5).length >= 3;
      if (box && left < 16) {                                                // one car at a time through a junction without signals
        if (nd.res && nd.res !== c && (nd.resT ?? 0) > t) target = Math.min(target, Math.max(0, (left - 9) / 1.5));
        else if (left < 12 && nd.res !== c && gap > 8) { nd.res = c; nd.resT = t + 3; c.rn = endNode; }   // only when the way beyond is clear
      }
      if (c.rn !== undefined) { const rn = this.nodes[c.rn]; if (rn.res === c && c.v > 0.3) rn.resT = t + 3; }   // held while moving through
      c.v += Math.max(-6 * dt, Math.min(2.5 * dt, target - c.v)); c.s += c.v * dt * c.dir;
      if (c.rn !== undefined && c.rn !== endNode) { const rn = this.nodes[c.rn], fromIt = rn === this.nodes[c.dir === 1 ? E.a : E.b] ? (c.dir === 1 ? c.s : E.len - c.s) : 99; if (fromIt > 10) { if (rn.res === c) rn.res = null; c.rn = undefined; } }
      if ((c.dir === 1 && c.s >= E.len) || (c.dir === -1 && c.s <= 0)) {
        if (c.nx < 0 || !N2 || !inR(nd.x, nd.z)) { if (c.rn !== undefined && this.nodes[c.rn].res === c) this.nodes[c.rn].res = null; this.cars.splice(i, 1); continue; }
        if ((byLane.get(`${c.nx}:${d2}:${l2}`) ?? []).some((o) => { return o !== c && (d2 === 1 ? o.s : N2!.len - o.s) < 6.5; })) { c.s = c.dir === 1 ? E.len : 0; c.v = 0; continue; }   // the way in is taken
        if (nd.stop) c.wait = 1.2;
        { const ok = `${c.e}:${c.dir}:${c.lane}`, L = byLane.get(ok); if (L) L.splice(L.indexOf(c), 1); }   // in its new lane at once, so a car arriving this same frame sees it
        c.e = c.nx; c.dir = d2; c.s = d2 === 1 ? 0 : N2.len; c.lane = l2; c.vmax = N2.v * (0.9 + Math.random() * 0.2); c.rt!.shift(); c.nx = -1;
        { const nk = `${c.e}:${c.dir}:${c.lane}`; (byLane.get(nk) ?? byLane.set(nk, []).get(nk)!).push(c); }
      }
    }

    // people: walkers wherever the halo and homes say people are, more by day and in mild weather
    const nearWalk = this.walk.filter((e) => { const E = this.edges[e]; return inR((E.ax + E.bx) / 2, (E.az + E.bz) / 2) && !this.inRoad(e, nearDrive); });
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
      const E = this.edges[p.e];
      { const off = E.c <= 5 ? (E.hw + 2.6) * p.side : 0.6 * p.side, cl = (v: number) => Math.min(E.len, Math.max(0, v));
        const [px0, pz0] = this.pos(E, cl(p.s), off, p.dir), [qx, qz] = this.pos(E, cl(p.s + p.dir * 1.5), off, p.dir);
        let near = false, inside = false;                                    // a car where I am about to step (or where it will be in 1.5 s): wait
        const foot = (o: (typeof ob)[number], x: number, z: number, sweep: number) => { const rx = x - o.x, rz = z - o.z, al = Math.max(-o.len, Math.min(sweep, rx * o.fx + rz * o.fz)); return Math.hypot(rx - o.fx * al, rz - o.fz * al); };
        for (let ix = Math.floor(qx / G) - 3; ix <= Math.floor(qx / G) + 3; ix++) for (let iz = Math.floor(qz / G) - 3; iz <= Math.floor(qz / G) + 3; iz++) for (const j of grid.get(ix * 65536 + iz) ?? []) {
          const o = ob[j]; if (o.car === -2) continue;
          const dNow = foot(o, px0, pz0, o.len), dStep = foot(o, qx, qz, o.len), dPath = foot(o, qx, qz, Math.max(o.len, o.v * 1.5)), r = o.car === -1 ? 0.6 : 0;
          if (dNow < 1.4 + r) { if (dStep <= dNow) inside = true; continue; }  // already against it: step away, never stand in it
          if (dStep < 1.6 + r || (dPath < 2.2 + r && (o.v > 1 || (o.c as any)?.blk !== 'ped'))) near = true;
        }
        if (inside) { p.dir = (p.dir * -1) as 1 | -1; p.side = (p.side * -1) as 1 | -1; p.cl = undefined; p.nx = undefined; }
        else if (near) { p.bt = (p.bt ?? 0) + dt; if (p.bt > 2.5) { p.dir = (p.dir * -1) as 1 | -1; p.side = (p.side * -1) as 1 | -1; p.bt = 0; p.cl = undefined; p.nx = undefined; } continue; }   // blocked a while: turn back
        else p.bt = 0; }   // blocked a while: turn back
      { const lp = p.dir === 1 ? E.len - p.s : p.s, en = p.dir === 1 ? E.b : E.a, nd = this.nodes[en], drv = nd.out.filter((o) => o !== p.e && this.edges[o].c <= 5);
        const hwX = drv.reduce((m, o) => Math.max(m, this.edges[o].hw), 0);
        if (p.cl !== en && drv.length >= 2 && lp <= hwX + 2.6) {               // at the kerb, before stepping into the cross street
          if (p.nx === undefined) p.nx = this.next(en, p.e, nearWalk, false, Number.isNaN(p.tx) ? undefined : p.tx, Number.isNaN(p.tz) ? undefined : p.tz);
          const coming = ob.some((o) => o.car >= 0 && o.v > 1.5 && Math.hypot(o.x - nd.x, o.z - nd.z) < 30 && (nd.x - o.x) * o.fx + (nd.z - o.z) * o.fz > 0);
          if (p.nx >= 0 && nd.sig && !this.green(nd, this.edges[p.nx], t)) { p.wait = 1 + Math.random() * 2; continue; }   // wait for the walk light
          if (!nd.sig && coming) { p.wait = 0.8; continue; }                    // a car is coming: wait
          if (!nd.sig && Math.random() < 0.3) { p.wait = 0.5 + Math.random(); p.cl = en; continue; }   // look both ways
          p.cl = en;
        } }
      p.s += p.v * dt * p.dir;
      if (!Number.isNaN(p.tx)) { const [x, z] = this.pos(E, Math.min(E.len, Math.max(0, p.s)), 0, p.dir); if (Math.hypot(x - p.tx, z - p.tz) < 14) { p.dwell = 20 + Math.random() * 160; continue; } }
      if (p.s > E.len || p.s < 0) {
        const endNode = p.s > E.len ? E.b : E.a, nd = this.nodes[endNode];
        p.s = Math.min(E.len, Math.max(0, p.s));
        const n2 = p.nx !== undefined && p.nx >= 0 && this.nodes[endNode].out.includes(p.nx) ? p.nx : this.next(endNode, p.e, nearWalk, false, Number.isNaN(p.tx) ? undefined : p.tx, Number.isNaN(p.tz) ? undefined : p.tz); p.nx = undefined;
        if (n2 < 0 || !inR(nd.x, nd.z)) { this.peds.splice(i, 1); continue; }
        const N2 = this.edges[n2]; p.e = n2; p.dir = N2.a === endNode ? 1 : -1; p.s = p.dir === 1 ? 0 : N2.len;
      }
    }
    this.demo.style.display = 'block';
    // incidents at their real frequency in view (rolled once a second), and the responses to them
    if (t - this.lastRoll > 1) {
      this.lastRoll = t;
      const vkm = nearDrive.reduce((a, e) => a + (this.edges[e].adt * this.edges[e].len) / 1000, 0);   // vehicle-km a day in view
      if (Math.random() < (vkm * 2.5e-6) / 86400) this.incident('collision', cx, cz);
      let crimeRate = 0; const near: number[][] = [];
      for (const c of this.crimeCells) { const dx = c[0] - cx, dz = -c[1] - cz; if (dx * dx + dz * dz < R2) { crimeRate += c[2] * 0.01; near.push(c); } }   // reports a year in view (100 m cells)
      if (near.length && Math.random() < crimeRate / 31.5e6) {
        const tot = near.reduce((a, c) => a + c[2], 0); let r = Math.random() * tot, cell = near[0]; for (const c of near) { r -= c[2]; if (r <= 0) { cell = c; break; } }
        let rr = Math.random() * cell[2], cat = this.crimeCats[0]; for (let i = 0; i < this.crimeCats.length; i++) { rr -= cell[3 + i]; if (rr <= 0) { cat = this.crimeCats[i]; break; } }
        this.incident(cat, cell[0] + (Math.random() - 0.5) * 100, -cell[1] + (Math.random() - 0.5) * 100);
      }
      if (Math.random() < ((Math.PI * RADIUS * RADIUS) / 1e6) * (300 / 180) / 31.5e6) this.incident('fire', cx, cz);   // ~300 fires a year over ~180 km2
    }
    this.respond(dt, t);
    this.draw(t);
  }
  /** a simulated incident near (x, z): never a real one, never a real location */
  private incident(kind: string | undefined, x: number, z: number, demo = false) {
    if (!this.nodes.length) return;
    const KINDS: [string, number][] = [['collision', 3], ['assault', 2], ['break_and_enter', 2], ['theft', 2], ['robbery', 1], ['mischief', 1], ['fire', 1]];
    if (!kind) { const tot = KINDS.reduce((a, k) => a + k[1], 0); let r = Math.random() * tot; kind = KINDS[0][0]; for (const [k, w] of KINDS) { r -= w; if (r <= 0) { kind = k; break; } } }
    let best = -1, bd = Infinity;                                            // the nearest street node (a junction for collisions)
    for (let i = 0; i < this.nodes.length; i++) { const nd = this.nodes[i], dr = nd.out.filter((e) => this.edges[e].c <= 5).length; if (!dr || (kind === 'collision' && dr < 3)) continue;
      const d = (nd.x - x) ** 2 + (nd.z - z) ** 2 + (demo ? 0 : Math.random() * 4e4); if (d < bd) { bd = d; best = i; } }
    if (best < 0) return;
    const nd = this.nodes[best], now = performance.now() / 1000, id = ++this.incId;
    const LABEL: Record<string, string> = { collision: 'a collision', assault: 'an assault', break_and_enter: 'a break-in', theft: 'a theft', theft_from_vehicle: 'a theft from a vehicle', auto_theft: 'a stolen vehicle', robbery: 'a robbery', mischief: 'mischief', other: 'a call for police', fire: 'a fire' };
    const CALL: Record<string, Unit['kind'][]> = { collision: ['police', 'ems'], assault: ['police', 'police', 'ems'], robbery: ['police', 'police'], fire: ['fire', 'fire', 'police', 'ems'] };
    const inc: Inc = { id, kind, label: LABEL[kind] ?? 'a call for police', x: nd.x, z: nd.z, node: best, t0: now, until: now + (kind === 'fire' ? 420 : 300) };
    if (kind === 'fire') { const E = this.edges[nd.out[0]], o = E.a === best ? this.nodes[E.b] : this.nodes[E.a], L = Math.hypot(o.x - nd.x, o.z - nd.z) || 1, sd = Math.random() < 0.5 ? 1 : -1, t = Math.min(25, L / 2);
      inc.x = nd.x + ((o.x - nd.x) / L) * t - ((o.z - nd.z) / L) * 16 * sd; inc.z = nd.z + ((o.z - nd.z) / L) * t + ((o.x - nd.x) / L) * 16 * sd; }   // a building on the block, not the road
    if (kind === 'collision') inc.crash = [[nd.x + 4, nd.z + 2, Math.random() * 6], [nd.x - 1, nd.z - 3, Math.random() * 6]];
    this.incs.push(inc);
    const call = CALL[kind] ?? ['police'], sent: string[] = [];
    for (const k of call) if (this.dispatch(k, inc)) sent.push(k === 'ems' ? 'EMS' : k === 'fire' ? 'fire' : 'police');
    this.note.textContent = `Simulated: ${inc.label} nearby${sent.length ? ' — ' + [...new Set(sent)].join(', ') + ' responding' : ''}. Drawn from the area's rates, not a real event${demo ? ' (triggered here)' : ''}.`;
    this.note.style.display = 'block'; clearTimeout((this as any)._nt); (this as any)._nt = setTimeout(() => (this.note.style.display = 'none'), 9000);
  }
  /** send a unit from the nearest station of its kind (or from the edge of the loaded streets toward it), by the quickest route */
  private dispatch(kind: Unit['kind'], inc: Inc) {
    const sts = this.stations.filter((q) => q.kind === kind || (kind === 'ems' && q.kind === 'hospital')); if (!sts.length) return false;
    const st = sts.reduce((a, b) => ((a.x - inc.x) ** 2 + (a.z - inc.z) ** 2 < (b.x - inc.x) ** 2 + (b.z - inc.z) ** 2 ? a : b));
    let start = -1, sd = Infinity;
    for (let i = 0; i < this.nodes.length; i++) { const nd = this.nodes[i]; if (!nd.out.some((e) => this.edges[e].c <= 5)) continue; const d = (nd.x - st.x) ** 2 + (nd.z - st.z) ** 2; if (d < sd) { sd = d; start = i; } }
    const path = this.route(start, inc.node); if (!path || path.length < 2) return false;
    const nth = this.units.filter((u) => u.inc === inc.id && u.kind === kind).length;           // a second unit of a kind leaves a few seconds behind
    this.units.push({ kind, path, pi: 0, s: 0, state: 'go', until: 0, inc: inc.id, x: this.nodes[start].x, z: this.nodes[start].z, yaw: 0, v: 0, wait: performance.now() / 1000 + nth * 4 });
    return true;
  }
  private route(a: number, b: number): number[] | null {                    // Dijkstra on driving time
    if (a < 0 || b < 0) return null;
    const dist = new Map<number, number>([[a, 0]]), prev = new Map<number, number>(), open: [number, number][] = [[0, a]], done = new Set<number>();
    while (open.length) {
      let bi = 0; for (let i = 1; i < open.length; i++) if (open[i][0] < open[bi][0]) bi = i;
      const [d, n] = open.splice(bi, 1)[0]; if (done.has(n)) continue; done.add(n); if (n === b) break; if (done.size > 6000) return null;
      for (const e of this.nodes[n].out) { const E = this.edges[e]; if (E.c > 5) continue; const o = E.a === n ? E.b : E.a, nd = d + E.len / Math.max(5, E.v); if (nd < (dist.get(o) ?? Infinity)) { dist.set(o, nd); prev.set(o, n); open.push([nd, o]); } }
    }
    if (!prev.has(b) && a !== b) return null;
    const path = [b]; while (path[path.length - 1] !== a) path.push(prev.get(path[path.length - 1])!); return path.reverse();
  }
  private respond(dt: number, t: number) {
    const now = performance.now() / 1000;
    this.incs = this.incs.filter((i) => now < i.until);
    for (let k = this.units.length - 1; k >= 0; k--) {
      const u = this.units[k], inc = this.incs.find((i) => i.id === u.inc);
      if (u.state === 'on') { if (!inc || now > u.until) { u.state = 'back'; u.path.reverse(); u.pi = 0; u.s = 0; } continue; }
      if (now < u.wait) continue;
      const a = this.nodes[u.path[u.pi]], b = this.nodes[u.path[u.pi + 1]];
      if (!b) { if (u.state === 'go') { u.state = 'on'; u.until = now + (u.kind === 'ems' ? 180 : u.kind === 'fire' ? 360 : 240) * (0.7 + Math.random() * 0.6); u.x += (Math.random() - 0.5) * 14; u.z += (Math.random() - 0.5) * 14; } else this.units.splice(k, 1); continue; }
      const len = Math.hypot(b.x - a.x, b.z - a.z), red = b.sig && u.s > len - 15;
      u.v += Math.max(-8 * dt, Math.min(3 * dt, (red ? 5 : 19) - u.v)); u.s += u.v * dt;     // lights and sirens: fast, slowing through intersections
      if (u.s >= len) { u.pi++; u.s -= len; continue; }
      const f = u.s / len, ux = (b.x - a.x) / len, uz = (b.z - a.z) / len; u.x = a.x + (b.x - a.x) * f - uz * 3.2; u.z = a.z + (b.z - a.z) * f + ux * 3.2; u.yaw = Math.atan2(ux, uz);   // in the right-hand lane
      for (const c of this.cars) {                                          // cars nearby pull over and wait
        const E = this.edges[c.e], [cx2, cz2] = this.pos(E, c.s, 0, c.dir); if ((cx2 - u.x) ** 2 + (cz2 - u.z) ** 2 < 45 * 45) { c.v = Math.min(c.v, 1); c.wait = Math.max(c.wait, 1.5); }
      }
    }
    void t;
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
      const E = this.edges[c.e], lo = this.laneOff(E, c.lane); c.lo = c.lo === undefined ? lo : c.lo + (lo - c.lo) * 0.08;   // drift between lanes, never jump
      const [x, z, yaw] = this.pos(E, c.s, c.lo, c.dir);
      this.p.set(x, h(x, z), z); this.q.setFromAxisAngle(up, yaw - Math.PI / 2); this.m.compose(this.p, this.q, this.sc);
      put(this.car.body, n, c.col); put(this.car.glass, n, 0x1d2430); put(this.car.wheels, n, 0x141414); n++;
    }
    for (const im of Object.values(this.car)) { im.count = n; im.instanceMatrix.needsUpdate = true; im.instanceColor!.needsUpdate = true; }
    n = 0;
    const hip = new THREE.Matrix4(), swing = new THREE.Matrix4(), base = new THREE.Matrix4(), tn = [0, 0];
    this.pedPts.length = 0;
    for (const p of this.peds) {
      let x = p.x, z = p.z, yaw = 0; const kid = p.mode === 1 && Math.sin(p.ph * 0.07) > -0.3;
      if (!p.mode) { const E = this.edges[p.e], off = E.c <= 5 ? (E.hw + 2.6) * p.side : 0.6 * p.side; [x, z, yaw] = this.pos(E, Math.min(E.len, Math.max(0, p.s)), off, p.dir); }   // side of travel, so it holds across segments stored either way
      else if (p.mode === 2) yaw = p.ph * 0.25 + Math.PI;                       // skaters face along their loop
      if (p.mode === 4 || p.mode === 5) yaw = p.yaw ?? 0;
      this.pedPts.push(x, z);                                               // where people are, for cars to yield to next frame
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
    if (this.furnDirty && this.en.city.heightData) {                          // fixed furniture, rebuilt as tiles load
      this.furnDirty = false; const F = this.furn, n = { stop: 0, bench: 0, planter: 0 }, place = (x: number, z: number, yaw: number) => { this.p.set(x, h(x, z), z); this.q.setFromAxisAngle(up, yaw); this.m.compose(this.p, this.q, this.sc); };
      for (const d of this.dest) {
        if (d.k !== 'bus_stop' || n.stop >= 1500) continue;
        let be = -1, bd = 25 * 25; for (const e of this.drive) { const E = this.edges[e]; if (E.c > 5) continue; const dx = E.bx - E.ax, dz = E.bz - E.az, t = Math.max(0, Math.min(1, ((d.x - E.ax) * dx + (d.z - E.az) * dz) / (E.len * E.len || 1))), q = (E.ax + dx * t - d.x) ** 2 + (E.az + dz * t - d.z) ** 2; if (q < bd) { bd = q; be = e; } }
        if (be < 0) continue;
        const E = this.edges[be], ux = (E.bx - E.ax) / E.len, uz = (E.bz - E.az) / E.len, t = (d.x - E.ax) * ux + (d.z - E.az) * uz, sd = (d.x - E.ax) * -uz + (d.z - E.az) * ux >= 0 ? 1 : -1;
        place(E.ax + ux * t - uz * (E.hw + 1.1) * sd, E.az + uz * t + ux * (E.hw + 1.1) * sd, Math.atan2(ux, uz)); put(F.stop, n.stop++, 0x2a5aa0);
      }
      const indoors = (x: number, z: number) => h(x, z) - Math.min(h(x + 15, z), h(x - 15, z), h(x, z + 15), h(x, z - 15)) > 2.5;   // a mall walkway under a roof
      for (const e of this.walk) {
        const E = this.edges[e]; if (E.c !== 7 || E.len < 10) continue;
        for (let s = 6, k = 0; s < E.len - 4 && n.bench < 600 && n.planter < 600; s += 14, k++) for (const sd of [1, -1] as const) {
          const [x, z, yaw] = this.pos(E, s, 3.6 * sd, 1);
          if (indoors(x, z)) continue;
          if ((k + (sd > 0 ? 0 : 1)) % 2) { place(x, z, yaw + (sd > 0 ? -Math.PI / 2 : Math.PI / 2)); put(F.bench, n.bench++, 0x7a5236); } else { place(x, z, yaw); put(F.planter, n.planter, 0x8d8880); put(F.green, n.planter++, 0x3f6e2c); }
        }
      }
      F.stop.count = n.stop; F.bench.count = n.bench; F.planter.count = F.green.count = n.planter;
      for (const im of Object.values(F)) { im.instanceMatrix.needsUpdate = true; im.instanceColor!.needsUpdate = true; }
    }
    for (const im of Object.values(this.furn)) im.visible = true;
    let sn = 0; const ln = new THREE.Matrix4();
    for (const sg of this.signals) {                                        // pole and head fixed; the lit lamp follows the phase the cars obey
      if (sn >= 1600) break;
      const nd = this.nodes[sg.node], E = this.edges[sg.edge], go = this.green(nd, E, t), left = 30 - ((t + (nd.x * 0.37 + nd.z * 0.23)) % 30);
      const col = go ? (left < 3 ? 0xffb21e : 0x2ee66b) : 0xff3a2e, dy = col === 0x2ee66b ? -0.32 : col === 0xffb21e ? 0 : 0.32;
      this.p.set(sg.x, h(sg.x, sg.z), sg.z); this.q.setFromAxisAngle(up, sg.yaw); this.m.compose(this.p, this.q, this.sc);
      put(this.poles, sn, 0x3a3d42); put(this.heads, sn, 0x1d1f22);
      ln.makeTranslation(0.18, 4.4 + dy, 3.05); this.m.multiply(ln); put(this.lamps, sn, col); sn++;
    }
    let ln2 = sn, vn = 0, tn2 = 0, smn = 0, cn2 = this.car.body.count; const tt = performance.now() / 1000;
    for (const inc of this.incs) {
      for (const [x, z, yaw] of inc.crash ?? []) { if (cn2 >= MAX_CARS) break; this.p.set(x, h(x, z), z); this.q.setFromAxisAngle(up, yaw); this.m.compose(this.p, this.q, this.sc); put(this.car.body, cn2, 0x8a8f96); put(this.car.glass, cn2, 0x1d2430); put(this.car.wheels, cn2, 0x141414); cn2++; }
      if (inc.kind === 'fire') for (let k = 0; k < 26 && smn < 400; k++) {                // a column of smoke drifting with the wind, and the glow under it
        const age = ((tt * 0.35 + k / 26) % 1), r = 1 + age * 3.5, wx2 = U.uWind.value.x * age * 25, wz2 = U.uWind.value.y * age * 25;
        this.p.set(inc.x + wx2 + Math.sin(k * 7.1) * 2, h(inc.x, inc.z) + 4 + age * 45, inc.z + wz2 + Math.cos(k * 3.3) * 2); this.sc.set(r, r, r); this.q.identity(); this.m.compose(this.p, this.q, this.sc); this.sc.set(1, 1, 1);
        put(this.smoke, smn++, age < 0.15 ? 0x6a5e56 : 0x8e8c89);
        if (k === 0 && ln2 < 1600) { this.p.set(inc.x, h(inc.x, inc.z) + 2, inc.z); this.sc.set(9, 6, 9); this.m.compose(this.p, this.q, this.sc); this.sc.set(1, 1, 1); put(this.lamps, ln2++, Math.sin(tt * 13) > 0 ? 0xff7a1a : 0xffa53a); }
      }
    }
    this.car.body.count = this.car.glass.count = this.car.wheels.count = cn2;
    for (const u of this.units) {
      const y = h(u.x, u.z); this.p.set(u.x, y, u.z); this.q.setFromAxisAngle(up, u.yaw - Math.PI / 2); this.m.compose(this.p, this.q, this.sc);
      if (u.kind === 'police') { if (cn2 < MAX_CARS) { put(this.car.body, cn2, 0xf4f4f2); put(this.car.glass, cn2, 0x1d2430); put(this.car.wheels, cn2, 0x141414); cn2++; } }
      else if (u.kind === 'ems') put(this.van, vn++, 0xf6f6f2); else put(this.truck, tn2++, 0xc4201c);
      const blink = Math.floor(tt * 4) % 2, top = u.kind === 'police' ? 1.55 : u.kind === 'ems' ? 2.75 : 3.3;
      for (const sideL of [-0.45, 0.45]) if (ln2 < 1600) { const lm = new THREE.Matrix4().makeTranslation(0, top, sideL).multiply(new THREE.Matrix4().makeScale(3, 2.2, 3)); const mm = this.m.clone().multiply(lm); this.lamps.setMatrixAt(ln2, mm); this.lamps.setColorAt(ln2++, this.col.setHex((sideL < 0) === !!blink ? (u.kind === 'police' ? 0x2a6cff : 0xff2a2a) : 0xff2a2a)); }
    }
    this.car.body.count = this.car.glass.count = this.car.wheels.count = cn2; this.van.count = vn; this.truck.count = tn2; this.smoke.count = smn;
    for (const im of [this.van, this.truck, this.smoke, ...Object.values(this.car)]) { im.instanceMatrix.needsUpdate = true; im.instanceColor!.needsUpdate = true; }
    this.poles.count = this.heads.count = sn; this.lamps.count = ln2;
    for (const im of [this.poles, this.heads, this.lamps]) { im.instanceMatrix.needsUpdate = true; im.instanceColor!.needsUpdate = true; }
    void t;
  }
}
