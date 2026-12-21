"""
Border vacuums, after Jane Jacobs (The Death and Life of Great American Cities, 1961, ch. 14 "The curse of border
vacuums"): a large single use, or a line people cannot cross, gets little use along its edge, and the streets beside it
go quiet; the fewer the ways across, the deeper the vacuum.

Barriers, from the bake's OpenStreetMap layers (local metres):
  lines  main-line railways and expressways (motorway, trunk). Each stretch is as strong as the walk between crossings
         along it: crossings are walkable streets and paths that meet or cross it (at grade, bridge or underpass).
         Strength = clamp(spacing / 400 m, 0.15, 1).
  areas  parking fields over 4,000 m2, industrial land, rail yards: strength = clamp(area / 40,000 m2, 0.2, 1).
The field at a point is the strongest nearby barrier, fading as exp(-distance / 110 m), on a 50 m grid.

The halo glow and the simulated pedestrians are damped by 1 - 0.6 x vacuum (cities/regina/halo/rules.json "vacuum").
The strengths, distances and damping are this map's calibration of a qualitative argument, not Jacobs's numbers.

  CITY=regina python vacuum.py <G> <OUT>       writes <OUT>/vacuum.json
"""
import json, os, pickle, sys
import numpy as np, shapely, shapely.ops
from shapely.geometry import LineString

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '../../../tools/bake'))
from geo import CITY, fwd  # noqa: E402

G, OUT = sys.argv[1], sys.argv[2]
L = pickle.load(open(f'{G}/osm/layers.pkl', 'rb'))
CELL, FADE, SPACING, SEG = 50.0, 110.0, 400.0, 100.0

walk = [r[0] for r in L['road'] if r[1] >= 2 and r[1] != 6]                # streets, plazas, paths (not service lanes)
wtree = shapely.STRtree(walk)
lines = []
for r in L['road']:
    if r[1] <= 1: lines.append(r[0])                                         # motorway, trunk
rail = L.get('rail', [])
for x in rail:                                                             # (geom, kind, bridge, tunnel, layer, name, service, usage)
    g = x[0] if isinstance(x, tuple) else x
    if isinstance(x, tuple) and (x[1] != 'rail' or (len(x) > 6 and x[6])): continue   # running track only: no sidings, yards, spurs
    if g is not None and g.geom_type in ('LineString', 'MultiLineString'): lines.append(g)
print('barrier lines', len(lines))

# each barrier line, cut into ~100 m stretches; a stretch's strength is the spacing of crossings around it
stretches = []
for g in lines:
    for part in shapely.get_parts(g):
        if part.length < 30: continue
        cross = [part.project(p) for k in wtree.query(part, predicate='intersects') for p in shapely.get_parts(part.intersection(walk[k])) if p.geom_type == 'Point']
        cross = np.sort(np.array(cross)) if cross else np.array([])
        n = max(1, int(part.length // SEG))
        for i in range(n):
            a, b = part.length * i / n, part.length * (i + 1) / n; m = (a + b) / 2
            if len(cross):
                lo = cross[cross <= m]; hi = cross[cross >= m]
                gap = (hi[0] if len(hi) else part.length + SPACING) - (lo[-1] if len(lo) else -SPACING)
            else: gap = part.length + 2 * SPACING
            stretches.append((shapely.ops.substring(part, a, b), float(np.clip(gap / SPACING, 0.15, 1.0))))
areas = []
for g, kind, *_ in L['area']:
    if kind in ('parking', 'industrial', 'railyard') and g.area > (4000 if kind == 'parking' else 0):
        areas.append((g, float(np.clip(g.area / 40000, 0.2, 1.0))))
print('stretches', len(stretches), 'areas', len(areas))

B = CITY['bounds']; X0, N0 = (float(v) for v in fwd(B['west'], B['south'])); X1, N1 = (float(v) for v in fwd(B['east'], B['north']))
xs = np.arange(X0 + CELL / 2, X1, CELL); ns = np.arange(N0 + CELL / 2, N1, CELL)
field = np.zeros((len(ns), len(xs)), 'f4')
R = FADE * 3
for geom, s in stretches + areas:
    x0, n0, x1, n1 = geom.bounds
    i0, i1 = np.searchsorted(xs, x0 - R), np.searchsorted(xs, x1 + R); j0, j1 = np.searchsorted(ns, n0 - R), np.searchsorted(ns, n1 + R)
    if i1 <= i0 or j1 <= j0: continue
    gx, gn = np.meshgrid(xs[i0:i1], ns[j0:j1])
    d = shapely.distance(geom, shapely.points(gx.ravel(), gn.ravel())).reshape(gx.shape)
    v = s * np.exp(-d / FADE)
    if geom.geom_type in ('Polygon', 'MultiPolygon'): v = np.where(d == 0, s, v)
    field[j0:j1, i0:i1] = np.maximum(field[j0:j1, i0:i1], v)
cells = [[round(float(xs[i]), 1), round(float(ns[j]), 1), round(float(field[j, i]), 3)] for j, i in zip(*np.nonzero(field > 0.05))]
json.dump({'cell': CELL, 'fade_m': FADE, 'spacing_m': SPACING, 'source': 'OpenStreetMap (ODbL); method: Jacobs, Death and Life ch. 14, calibrated by this map', 'cells': cells},
          open(os.path.join(OUT, 'vacuum.json'), 'w'), separators=(',', ':'))
print('cells', len(cells), 'share of frame over 0.3:', round(float((field > 0.3).mean()), 3))
