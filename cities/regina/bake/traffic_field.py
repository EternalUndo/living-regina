"""
Traffic intensity for the social-sentiment score: vehicle-km per day per km2 from the baked street tiles (City 2024-25
counts where matched, typical volumes by road class elsewhere, as the street simulation uses), on a 100 m grid,
smoothed (sigma 120 m).   python traffic_field.py <OUT>      reads <OUT>/s/*.json, writes <OUT>/traffic.json
"""
import glob, json, os, sys
import numpy as np
from scipy import ndimage
OUT = sys.argv[1]; CELL = 100.0
DEF = [30000, 20000, 15000, 9000, 4000, 450, 120]
seen, segs = set(), []
for f in glob.glob(f'{OUT}/s/*_*.json'):
    for w in json.load(open(f))['ways']:
        if w['id'] in seen or w['c'] > 6: continue
        seen.add(w['id']); adt = w.get('adt') or DEF[w['c']]
        for (x0, n0, _), (x1, n1, _) in zip(w['pts'], w['pts'][1:]): segs.append((x0, n0, x1, n1, adt))
a = np.array(segs); mx, mn = (a[:, 0] + a[:, 2]) / 2, (a[:, 1] + a[:, 3]) / 2; L = np.hypot(a[:, 2] - a[:, 0], a[:, 3] - a[:, 1]) / 1000
x0, n0 = mx.min(), mn.min(); I = ((mx - x0) // CELL).astype(int); J = ((mn - n0) // CELL).astype(int)
grid = np.zeros((J.max() + 1, I.max() + 1)); np.add.at(grid, (J, I), a[:, 4] * L / (CELL * CELL / 1e6))
grid = ndimage.gaussian_filter(grid, 120 / CELL)
cells = [[round(float(x0 + (i + 0.5) * CELL), 1), round(float(n0 + (j + 0.5) * CELL), 1), round(float(grid[j, i]))] for j, i in zip(*np.nonzero(grid > 500))]
json.dump({'unit': 'vehicle-km per day per km2', 'cell': CELL, 'cells': cells}, open(f'{OUT}/traffic.json', 'w'), separators=(',', ':'))
print('segments', len(segs), 'cells', len(cells), 'p50/p95/max', np.percentile(grid[grid > 500], [50, 95]).round(), round(float(grid.max())))
