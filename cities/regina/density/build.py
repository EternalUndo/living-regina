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
# Open to the public, so no square may describe a household: residents are summed over 200 m squares, squares under MIN people
# are left blank, and the rest are rounded to 10 and spread evenly over the 50 m squares the page draws.
BIG = 4; MIN = 20; big = {}
for (i, j), v in grid.items(): big[(i // BIG, j // BIG)] = big.get((i // BIG, j // BIG), 0) + v
kept = {k: round(v, -1) for k, v in big.items() if v >= MIN}
cells = [[(I * BIG + a + 0.5) * CELL, (J * BIG + b + 0.5) * CELL, round(v / BIG ** 2, 2)] for (I, J), v in sorted(kept.items()) for a in range(BIG) for b in range(BIG)]
json.dump({'cell': CELL, 'unit': 'residents', 'source': '2021 Census blocks, estimated; averaged over 200 m squares, squares under 20 people left blank', 'cells': cells},
          open(os.path.join(OUT, 'pop.json'), 'w'), separators=(',', ':'))
print('squares', len(kept), 'blank', len(big) - len(kept), 'residents shown', round(sum(kept.values())), 'of', round(sum(grid.values())))
