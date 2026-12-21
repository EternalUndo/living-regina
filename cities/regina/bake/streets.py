"""
The street network for the street simulation (cars, pedestrians) and for Jacobs-style border vacuums.

From the OpenStreetMap extract: every highway way inside the frame with its class, lanes, one-way, speed, sidewalk and
name; nodes tagged traffic_signals, stop, give_way and crossing; railways (barriers). Plus destinations: shops and
amenities (Regina data store's OSM businesses) and transit stops (Regina Transit GTFS).

Written per 1 km tile as <OUT>/s/<tx>_<ty>.json (local metres, the bake's frame: x east, n north, 0.1 m), with
<OUT>/s/index.json listing the tiles. The browser loads only the tiles around the camera.

  CITY=regina python streets.py <G> <OUT>        OUT = web/public/city
"""
import collections, csv, json, os, sys
import osmium

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '../../../tools/bake'))
from geo import CITY, fwd  # noqa: E402

G, OUT = sys.argv[1], sys.argv[2]
B = CITY['bounds']; X0, N0 = fwd(B['west'], B['south']); X1, N1 = fwd(B['east'], B['north'])
X0, N0, X1, N1 = float(X0), float(N0), float(X1), float(N1)
TILE = 1000
CLASS = {'motorway': 0, 'motorway_link': 0, 'trunk': 1, 'trunk_link': 1, 'primary': 2, 'primary_link': 2, 'secondary': 3, 'secondary_link': 3,
         'tertiary': 4, 'tertiary_link': 4, 'residential': 5, 'living_street': 5, 'unclassified': 5, 'service': 6, 'pedestrian': 7,
         'footway': 8, 'cycleway': 8, 'path': 8, 'steps': 8, 'track': 9}
SPEED = {0: 100, 1: 80, 2: 60, 3: 50, 4: 50, 5: 40, 6: 20, 7: 5, 8: 5, 9: 15}     # km/h when not tagged (Regina: 40 on residential)

def q(x): return round(float(x), 1)

class H(osmium.SimpleHandler):
    def __init__(s):
        super().__init__(); s.ways = []; s.nodes = []; s.rail = []
    def node(s, n):
        hw = n.tags.get('highway'); cr = n.tags.get('crossing')
        if hw in ('traffic_signals', 'stop', 'give_way', 'crossing') or n.tags.get('railway') in ('level_crossing', 'crossing'):
            if not n.location.valid(): return
            x, y = fwd(n.location.lon, n.location.lat)
            if X0 <= x <= X1 and N0 <= y <= N1:
                s.nodes.append({'id': n.id, 'x': q(x), 'n': q(y), 'k': hw or n.tags.get('railway'), 'cr': cr or ''})
    def way(s, w):
        hw = w.tags.get('highway'); rw = w.tags.get('railway')
        if hw not in CLASS and rw not in ('rail', 'light_rail'): return
        try: pts = [(n.ref, *fwd(n.lon, n.lat)) for n in w.nodes]
        except osmium.InvalidLocationError: return
        if not any(X0 <= x <= X1 and N0 <= y <= N1 for _, x, y in pts): return
        geom = [[r, q(x), q(y)] for r, x, y in pts]
        if rw in ('rail', 'light_rail'):
            if not w.tags.get('service'): s.rail.append({'id': w.id, 'pts': geom, 'br': w.tags.get('bridge') == 'yes', 'tn': w.tags.get('tunnel') == 'yes'})
            return                                                    # sidings and yards are not barriers to walk along
        c = CLASS[hw]
        if c == 6 and w.tags.get('service') in ('parking_aisle', 'driveway', 'drive-through'): sub = w.tags.get('service')
        else: sub = ''
        ow = w.tags.get('oneway'); one = 1 if ow in ('yes', '1', 'true') or hw in ('motorway', 'motorway_link') or w.tags.get('junction') == 'roundabout' else -1 if ow == '-1' else 0
        def num(v, d):
            try: return int(str(v).split(';')[0].split()[0])
            except Exception: return d
        lanes = num(w.tags.get('lanes'), 1 if one else (4 if c <= 2 else 2 if c <= 5 else 1))
        sw = w.tags.get('sidewalk', '')
        s.ways.append({'id': w.id, 'c': c, 'hw': hw, 'sub': sub, 'one': one, 'lanes': lanes, 'spd': num(w.tags.get('maxspeed'), SPEED[c]),
                       'sw': sw, 'name': w.tags.get('name', ''), 'br': w.tags.get('bridge') == 'yes', 'tn': w.tags.get('tunnel') == 'yes', 'pts': geom,
                       'foot': w.tags.get('foot', '')})

h = H(); h.apply_file(f'{G}/osm/region.osm.pbf', locations=True)
print('ways', len(h.ways), 'rail', len(h.rail), 'control nodes', len(h.nodes))

# traffic: the City of Regina 2024-25 count map (average daily traffic, both directions), parsed in the sk-flow-map
# project onto the City centreline. Each street takes the count of the nearest counted piece running the same way.
import math
import numpy as np, shapely
TRAFFIC = os.path.expanduser('~/claude/sk-flow-map/web/data/regina_traffic.json')
if os.path.exists(TRAFFIC):
    td = json.load(open(TRAFFIC)); segs = []
    for sg in td['segs']:                                      # [lonlat points, band, adt, counted 2024-25 (1) or earlier (0), inherited?]
        pts, band, adt = sg[0], sg[1], sg[2]; inh = len(sg) > 4 and sg[4] == 1
        xy = np.column_stack(fwd(np.array([p[0] for p in pts]), np.array([p[1] for p in pts])))
        if adt and len(xy) > 1: segs.append((shapely.LineString(xy), adt, band, inh))
    tree = shapely.STRtree([g for g, *_ in segs]); hit = 0
    for w in h.ways:
        if w['c'] > 5: continue
        xy = np.array([[x, y] for _, x, y in w['pts']]); ln = shapely.LineString(xy)
        if ln.length < 1: continue
        got = []
        for f in np.linspace(0, 1, max(2, int(ln.length // 40) + 1)):      # sample along the street, not only its middle
            p0 = ln.interpolate(f, normalized=True); p1 = ln.interpolate(min(1, f + 0.02), normalized=True); p_ = ln.interpolate(max(0, f - 0.02), normalized=True)
            a = math.atan2(p1.y - p_.y, p1.x - p_.x); best = None
            for k in tree.query(p0.buffer(30)):
                g, adt, band, inh = segs[k]; c = np.asarray(g.coords); ex, ey = c[-1] - c[0]
                if abs(math.sin(math.atan2(ey, ex) - a)) > 0.5: continue
                dist = g.distance(p0)
                if dist < 30 and (best is None or dist < best[0]): best = (dist, adt, inh)
            if best: got.append(best)
        if got:
            adts = sorted(b[1] for b in got); w['adt'] = adts[len(adts) // 2]; w['adt_src'] = 'inherited' if all(b[2] for b in got) else 'counted'; hit += 1
    print('ways with a City traffic count', hit, 'of', sum(1 for w in h.ways if w['c'] <= 5))

# node degree: shared OSM node refs between ways are intersections
deg = collections.Counter()
for w in h.ways:
    if w['c'] <= 7:
        for i, (r, _, _) in enumerate(w['pts']): deg[r] += 2 if 0 < i < len(w['pts']) - 1 else 1

# destinations
dest = []
bj = json.load(open(os.path.expanduser('~/regina-data/places/osm-businesses-amenities.json')))
for e in bj['elements']:
    t = e.get('tags', {}); lat = e.get('lat') or (e.get('center') or {}).get('lat'); lon = e.get('lon') or (e.get('center') or {}).get('lon')
    if lat is None: continue
    kind = t.get('shop') and 'shop' or t.get('amenity') or t.get('leisure') or t.get('office') and 'office' or ''
    if not kind: continue
    x, y = fwd(lon, lat)
    if X0 <= x <= X1 and N0 <= y <= N1: dest.append({'x': q(x), 'n': q(y), 'k': kind, 'name': t.get('name', '')[:40]})
for r in csv.DictReader(open(os.path.expanduser('~/regina-data/infrastructure/transit-gtfs/stops.txt'), encoding='utf-8-sig')):
    x, y = fwd(float(r['stop_lon']), float(r['stop_lat']))
    if X0 <= x <= X1 and N0 <= y <= N1: dest.append({'x': q(x), 'n': q(y), 'k': 'bus_stop', 'name': r.get('stop_name', '')[:40]})
print('destinations', len(dest))

# tile them: a way goes to every tile its points touch
tiles = collections.defaultdict(lambda: {'ways': [], 'rail': [], 'nodes': [], 'dest': []})
def tk(x, y): return (int(x // TILE), int(y // TILE))
for w in h.ways:
    w['pts'] = [[x, y, deg.get(r, 0)] for r, x, y in w['pts']]
    for k in {tk(x, y) for x, y, _ in w['pts']}: tiles[k]['ways'].append(w)
for r in h.rail:
    r['pts'] = [[x, y] for _, x, y in r['pts']]
    for k in {tk(x, y) for x, y in r['pts']}: tiles[k]['rail'].append(r)
for n in h.nodes: tiles[tk(n['x'], n['n'])]['nodes'].append(n)
for d in dest: tiles[tk(d['x'], d['n'])]['dest'].append(d)
os.makedirs(f'{OUT}/s', exist_ok=True)
for (tx, ty), v in tiles.items():
    json.dump(v, open(f'{OUT}/s/{tx}_{ty}.json', 'w'), separators=(',', ':'))
json.dump({'tile': TILE, 'tiles': sorted([list(k) for k in tiles]), 'v': 1}, open(f'{OUT}/s/index.json', 'w'))
print('tiles', len(tiles), 'size MB', round(sum(os.path.getsize(f'{OUT}/s/{a}_{b}.json') for a, b in tiles) / 1e6, 1))
