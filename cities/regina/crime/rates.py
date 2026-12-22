"""
How often each kind of crime is reported, by area, for the street simulation and the social-sentiment score. Never
where any incident happened: daily counts by neighbourhood (crimemaps.ca, 2026, Regina data store crime/) are summed
per City subdivision, turned into reports per km2 per year, spread over the subdivision on a 100 m grid and smoothed
(sigma 250 m) so no block carries a real record. Reports with no neighbourhood are spread over the city by area.

  CITY=regina python rates.py <OUT>        writes <OUT>/crime.json: categories, per-year city totals, cells [x, n, total, *per category]
"""
import csv, datetime as dt, json, os, sys
import numpy as np, shapely
from scipy import ndimage
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '../../../tools/bake'))
from geo import CITY, fwd  # noqa: E402

OUT = sys.argv[1]; H = os.path.expanduser('~/regina-data')
rows = list(csv.DictReader(open(f'{H}/crime/crimemaps-daily-by-neighbourhood-2026.csv', encoding='utf-8')))
d0 = min(dt.date.fromisoformat(r['date']) for r in rows); d1 = max(dt.date.fromisoformat(r['date']) for r in rows); years = ((d1 - d0).days + 1) / 365.25
cats = sorted({r['category'] for r in rows})
by = {}
for r in rows: by.setdefault(r['neighbourhood'].strip().lower(), {}).setdefault(r['category'], 0); by[r['neighbourhood'].strip().lower()][r['category']] += int(r['count'])
subs = json.load(open(f'{H}/boundaries/subdivisions/subdivisions.geojson'))
polys = []
for f in subs['features']:
    g = shapely.geometry.shape(f['geometry'])
    def to_local(c):                                                       # the subdivisions file is lon/lat (WGS84)
        x, n = fwd(c[:, 0], c[:, 1]); return np.column_stack([x, n])
    polys.append((f['properties']['SUB_NAME'].strip().lower(), shapely.transform(g, to_local)))
B = CITY['bounds']; X0, N0 = (float(v) for v in fwd(B['west'], B['south'])); X1, N1 = (float(v) for v in fwd(B['east'], B['north']))
CELL = 100.0; xs = np.arange(X0 + CELL / 2, X1, CELL); ns = np.arange(N0 + CELL / 2, N1, CELL); gx, gn = np.meshgrid(xs, ns)
pts = shapely.points(gx.ravel(), gn.ravel()); field = np.zeros((len(cats), len(ns), len(xs)), 'f4'); inside = np.zeros(len(ns) * len(xs), bool)
for name, g in polys:
    m = shapely.contains(g, pts); inside |= m
    c = by.get(name)
    if not c or not m.any(): continue
    km2 = g.area / 1e6
    for i, k in enumerate(cats): field[i].ravel()[m] += c.get(k, 0) / years / km2
city_km2 = sum(g.area for _, g in polys) / 1e6; unk = by.get('(unknown)', {})
for i, k in enumerate(cats): field[i].ravel()[inside] += unk.get(k, 0) / years / city_km2
for i in range(len(cats)): field[i] = ndimage.gaussian_filter(field[i], 250 / CELL)
tot = field.sum(0); cells = []
for j, i in zip(*np.nonzero(tot > 0.5)):
    cells.append([round(float(xs[i]), 1), round(float(ns[j]), 1), round(float(tot[j, i]), 1)] + [round(float(field[c][j, i]), 1) for c in range(len(cats))])
city = {k: round(sum(v.get(k, 0) for v in by.values()) / years) for k in cats}
json.dump({'source': 'crimemaps.ca daily counts by neighbourhood (Regina Police Service data), via the Regina data store; smoothed, no locations', 'period': [d0.isoformat(), d1.isoformat()],
           'unit': 'reports per km2 per year', 'cell': CELL, 'categories': cats, 'city_per_year': city, 'cells': cells}, open(os.path.join(OUT, 'crime.json'), 'w'), separators=(',', ':'))
print('period', d0, d1, 'cells', len(cells), 'city per year', city, 'max total', round(float(tot.max()), 1))
