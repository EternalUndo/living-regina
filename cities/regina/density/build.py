"""
Where people live, for the population-density glow: residents per parcel (Regina data store, derived/parcel-estimates.csv:
2021 census blocks spread over their parcels by dwelling units, model v41), summed on a 50 m grid over the city frame.

  CITY=regina python build.py <OUT>        OUT = web/public/city   (writes <OUT>/pop.json: cells [[x, n, residents], ...])
"""
import csv, json, os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '../../../tools/bake'))
from geo import fwd  # noqa: E402
OUT = sys.argv[1]; CELL = 50
grid = {}
for r in csv.DictReader(open(os.path.expanduser('~/regina-data/derived/parcel-estimates.csv'), encoding='utf-8')):
    try: res = float(r['residents'] or 0); lon, lat = float(r['lon']), float(r['lat'])
    except ValueError: continue
    if res <= 0: continue
    x, n = fwd(lon, lat); k = (int(x // CELL), int(n // CELL)); grid[k] = grid.get(k, 0) + res
cells = [[(i + 0.5) * CELL, (j + 0.5) * CELL, round(v, 1)] for (i, j), v in grid.items()]
json.dump({'cell': CELL, 'unit': 'residents', 'source': 'Regina data store derived/parcel-estimates.csv (2021 census blocks, model v41)', 'total': round(sum(grid.values())), 'cells': cells},
          open(os.path.join(OUT, 'pop.json'), 'w'), separators=(',', ':'))
print('cells', len(cells), 'residents', round(sum(grid.values())), 'max per cell', max(grid.values()))
