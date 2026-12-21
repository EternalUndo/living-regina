"""
Recreation places for the community halo: playgrounds, pools, spray pads and rinks, with a Jane Jacobs-style
"eyes" score for each playground.

  CITY=regina python -I recreation.py <G>        writes <G>/halo/recreation.json   (G = .geo/regina)

Sources (all read-only):
  City of Regina Open Data ParksAndAmenities points      <G>/events/ref/city_amenities.geojson
  Rinks with live status (regina.ca/rinks)               <G>/events/rinks.geojson
  OpenStreetMap (same extract the bake uses)             <G>/osm/region.osm.pbf   (outlines, access, operator, opening_hours)
  Regina data store                                      ~/regina-data: derived/parcel-estimates.csv (residents, jobs),
                                                         places/osm-businesses-amenities.json, places/parks/parks.geojson,
                                                         boundaries/wards.geojson, infrastructure/road-centreline.geojson
  Seasons and hours: regina.ca pages read 2026-12-21 (see HOURS_SOURCES); typed in below, not scraped on every run,
  because the pages change with the season ("Closed for the season" in winter).

The eyes score (playgrounds only)
---------------------------------
Jacobs argues that play spaces work when they are watched and used, not when they are set apart. Ch. 2 introduces
"eyes on the street"; ch. 4 ("The uses of sidewalks: assimilating children") argues children are safest playing
where many adults are casually present along busy, short-block streets, and that children need an "unspecialized
outdoor home base" near home rather than an isolated play lot; ch. 5 ("The uses of neighborhood parks") argues a park
is used only when the surrounding district mixes uses that bring different people past it at different times of day,
and that parks set apart from that flow go empty and become unsafe (paraphrased, not quoted).

Five measures, each around the playground's own geometry (outline when OSM has one, else the City point):
  R  residents      sum of modelled residents of parcels whose inside point is within 150 m
  D  front doors    residential parcels (residents > 0) whose inside point is within 60 m; a parcel whose straight
                    line to the playground crosses a street centreline counts 1 (it faces the play space across a
                    street), one that does not cross a street counts 0.5 (most likely a back yard onto the park)
  J  jobs           sum of modelled jobs of parcels within 150 m
  B  use mix        distinct OSM business/destination categories within 150 m (shop=*, office=*, craft=*,
                    healthcare=*, and destination amenities such as cafe, school, clinic, restaurant, place of
                    worship), plus 1 for each time-of-day band they cover (daytime / all-day / evening)
  C  connectivity   street intersections (centreline nodes where 3+ street segments meet) per km2 within 150 m
                    of the playground centre
Each measure becomes a percentile p() among public Regina playgrounds (mid-rank for ties, so a playground with 0
businesses where most have 0 gets ~0.3, not 0). Then
  eyes = 0.30 p(R) + 0.25 p(D) + 0.15 p(J) + 0.15 p(B) + 0.15 p(C)          in [0, 1]
The weights are a judgement: residents and doors (people who are there all day, every day) count most, jobs, uses and
street grid support them. eyes_rank is eyes re-ranked to a percentile.
  kids_peak = 4 + 16 x eyes      ASSUMPTION, not calibrated: children at a summer after-school peak, from 4 at the most
                                 isolated playground to 20 at the best-watched; no Regina playground counts exist.
"""
import csv, json, math, os, re, sys, time
import numpy as np, shapely, osmium
from shapely import wkb
from shapely.geometry import Point, LineString, shape, mapping
from shapely.ops import unary_union

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '../../../tools/bake'))
from geo import fwd, inv, W, S, E, N  # noqa: E402

G = sys.argv[1]
RD = os.path.expanduser('~/regina-data')
R_EYES, R_DOOR, MATCH_M = 150.0, 60.0, 40.0
WEIGHTS = {'residents': 0.30, 'doors': 0.25, 'jobs': 0.15, 'uses': 0.15, 'connectivity': 0.15}
KIDS_BASE, KIDS_K = 4, 16
HOURS_SOURCES = {
    'pools': 'https://www.regina.ca/parks-recreation-culture/recreation-facilities/outdoor-swimming-pools-spray-pads/',
    'wascana': 'https://www.regina.ca/parks-recreation-culture/recreation-facilities/outdoor-swimming-pools-spray-pads/wascana-pool/',
    'sportplex': 'https://www.regina.ca/parks-recreation-culture/recreation-facilities/major-recreation-centres/sportplex/',
    'nwlc': 'https://www.regina.ca/parks-recreation-culture/recreation-facilities/major-recreation-centres/north-west-leisure-centre/',
    'sslc': 'https://www.regina.ca/parks-recreation-culture/recreation-facilities/major-recreation-centres/sandra-schmirler-leisure-centre/',
}
DAYLIGHT = {'text': 'daylight (no posted hours)', 'open': '08:00', 'close': '21:00', 'estimated': True,
            'basis': 'typical summer daylight use; no posted hours found'}

# ---------------------------------------------------------------- small helpers
def utm13_to_lonlat(e, n):
    """NAD83 / UTM 13N -> lon, lat (Snyder's inverse transverse Mercator, GRS80; NAD83 ~ WGS84 within ~1 m here)."""
    e = np.asarray(e, float) - 500000.0; n = np.asarray(n, float)
    a, f, k0 = 6378137.0, 1 / 298.257222101, 0.9996
    e2 = f * (2 - f); ep2 = e2 / (1 - e2)
    M = n / k0; mu = M / (a * (1 - e2 / 4 - 3 * e2 ** 2 / 64 - 5 * e2 ** 3 / 256))
    e1 = (1 - math.sqrt(1 - e2)) / (1 + math.sqrt(1 - e2))
    p1 = mu + (3 * e1 / 2 - 27 * e1 ** 3 / 32) * np.sin(2 * mu) + (21 * e1 ** 2 / 16 - 55 * e1 ** 4 / 32) * np.sin(4 * mu) \
        + (151 * e1 ** 3 / 96) * np.sin(6 * mu) + (1097 * e1 ** 4 / 512) * np.sin(8 * mu)
    C1 = ep2 * np.cos(p1) ** 2; T1 = np.tan(p1) ** 2
    N1 = a / np.sqrt(1 - e2 * np.sin(p1) ** 2); R1 = a * (1 - e2) / (1 - e2 * np.sin(p1) ** 2) ** 1.5
    D = e / (N1 * k0)
    lat = p1 - (N1 * np.tan(p1) / R1) * (D ** 2 / 2 - (5 + 3 * T1 + 10 * C1 - 4 * C1 ** 2 - 9 * ep2) * D ** 4 / 24
                                          + (61 + 90 * T1 + 298 * C1 + 45 * T1 ** 2 - 252 * ep2 - 3 * C1 ** 2) * D ** 6 / 720)
    lon = (D - (1 + 2 * T1 + C1) * D ** 3 / 6 + (5 - 2 * C1 + 28 * T1 - 3 * C1 ** 2 + 8 * ep2 + 24 * T1 ** 2) * D ** 5 / 120) / np.cos(p1)
    return -105.0 + np.degrees(lon), np.degrees(lat)

def local(g, crs='4326'):
    """lon/lat (or UTM 13N) geometry -> local metres."""
    if crs == '26913': return shapely.transform(g, lambda c: np.column_stack(fwd(*utm13_to_lonlat(c[:, 0], c[:, 1]))))
    return shapely.transform(g, lambda c: np.column_stack(fwd(c[:, 0], c[:, 1])))

def lonlat(x, n):
    lo, la = inv(x, n); return round(float(lo), 6), round(float(la), 6)

def ring(g):
    """Largest exterior ring of a local-metre polygon, as a lon/lat list."""
    if g is None or g.geom_type not in ('Polygon', 'MultiPolygon'): return None
    p = max(getattr(g, 'geoms', [g]), key=lambda q: q.area).simplify(0.5)
    c = np.asarray(p.exterior.coords); lo, la = inv(c[:, 0], c[:, 1])
    return [[round(float(a), 6), round(float(b), 6)] for a, b in zip(lo, la)]

def title(s):
    s = re.sub(r'\s+', ' ', (s or '').strip()).title()
    for a, b in ((' Of ', ' of '), (' And ', ' and '), ('Mc', 'Mc'), ("'S ", "'s "), (' - ', ' – ')): s = s.replace(a, b)
    return re.sub(r'\b(Ii|Iii)\b', lambda m: m.group(1).upper(), re.sub(r'\bMc([a-z])', lambda m: 'Mc' + m.group(1).upper(), s))

def pct(values, ref):
    """Mid-rank percentile of each value against the reference distribution."""
    ref = np.sort(np.asarray(ref, float)); v = np.asarray(values, float)
    lo = np.searchsorted(ref, v, 'left'); hi = np.searchsorted(ref, v, 'right')
    return (lo + hi) / 2 / len(ref)

# ---------------------------------------------------------------- inputs
t0 = time.time()
city = json.load(open(f'{G}/events/ref/city_amenities.geojson'))['features']
def city_pts(types):
    out = []
    for f in city:
        p = f['properties']
        if p['ASSET_TYPE'] in types:
            x, n = fwd(*f['geometry']['coordinates']); out.append(dict(p, x=float(x), n=float(n)))
    return out

wards = unary_union([shape(f['geometry']) for f in json.load(open(f'{RD}/boundaries/wards.geojson'))['features']])
CITY_LIMIT = local(wards).buffer(50)

parks, seen = [], set()
for f in json.load(open(f'{RD}/places/parks/parks.geojson'))['features']:
    p = f['properties']
    if p['OBJECTID'] in seen: continue           # the City's service repeats OBJECTIDs
    seen.add(p['OBJECTID']); parks.append((local(shape(f['geometry']), '26913'), p['TYPE'], p['NAME']))
park_tree = shapely.STRtree([g for g, _, _ in parks])

# OSM: playgrounds, splash pads, pools, water parks (with tags the bake's layers.pkl drops: access, operator, hours)
osm = []
fp = osmium.FileProcessor(f'{G}/osm/region.osm.pbf').with_locations().with_areas().with_filter(osmium.filter.KeyFilter('leisure', 'playground'))
fab = osmium.geom.WKBFactory()
for o in fp:
    t = {k: v for k, v in o.tags}
    le, pl = t.get('leisure'), t.get('playground')
    if le == 'playground' and pl in (None, 'splash_pad') or pl == 'splash_pad': kind = 'spraypad' if pl == 'splash_pad' else 'playground'
    elif le == 'swimming_pool': kind = 'pool'
    elif le == 'water_park': kind = 'waterpark'
    else: continue
    try:
        if o.is_node():
            if not (W < o.location.lon < E and S < o.location.lat < N): continue
            g = Point(fwd(o.location.lon, o.location.lat)); oid = f'osm:n{o.id}'
        elif o.is_area():
            g = wkb.loads(fab.create_multipolygon(o), hex=True)
            c = g.representative_point()
            if not (W < c.x < E and S < c.y < N): continue
            g = local(g); oid = f"osm:{'w' if o.from_way() else 'r'}{o.orig_id()}"
        else: continue
    except Exception: continue
    if not CITY_LIMIT.intersects(g): continue
    osm.append(dict(id=oid, kind=kind, g=g, name=t.get('name', ''), access=t.get('access', ''), operator=t.get('operator', ''),
                    opening_hours=t.get('opening_hours', ''), seasonal=t.get('seasonal', ''), indoor=t.get('indoor', ''),
                    covered=t.get('covered', ''), location=t.get('location', ''), building=t.get('building', '')))
del fp
print(f'OSM features in Regina: {len(osm)} ({round(time.time() - t0)} s)', flush=True)

def osm_of(kinds, public_only=True):
    return [o for o in osm if o['kind'] in kinds and not (public_only and o['access'] in ('private', 'no', 'customers'))]

def owner_by_place(g):
    """Who owns the ground: from the City parks/open-space layer the point falls in."""
    hits = [parks[i] for i in park_tree.query(g.representative_point(), predicate='intersects')]
    types = {t for _, t, _ in hits}
    if 'SCHOOL OPEN SPACE' in types: return 'school', 'City parks layer: school open space'
    if 'W.C.A. OPEN SPACE' in types: return 'other', 'City parks layer: Wascana Centre (Provincial Capital Commission) open space'
    if types & {'PARK OPEN SPACE', 'ENVIRONMENTAL RESERVE', 'STORM CHANNEL'}: return 'City', 'City parks layer: park open space'
    return 'other', 'not in a City park or school open space (OSM only: likely a daycare, apartment, church or private yard)'

def park_name(g):
    hits = [parks[i] for i in park_tree.query(g.representative_point(), predicate='intersects')]
    return title(hits[0][2]) if hits else ''

def match(pts, feats, radius):
    """Greedy one-to-one match of City points to OSM features by distance (0 = inside the outline)."""
    pairs = []
    tree = shapely.STRtree([f['g'] for f in feats]) if feats else None
    for i, p in enumerate(pts):
        if tree is None: break
        pt = Point(p['x'], p['n'])
        for j in tree.query(pt, predicate='dwithin', distance=radius):
            pairs.append((feats[j]['g'].distance(pt), i, int(j)))
    pairs.sort(); used_p, used_f, m = set(), set(), {}
    for d, i, j in pairs:
        if i in used_p or j in used_f: continue
        used_p.add(i); used_f.add(j); m[i] = (j, d)
    # an OSM feature that is not anyone's best match but lies within radius of a matched City point is part of it
    absorbed = {int(j) for _, i, j in pairs if i in used_p and j not in used_f}
    return m, used_f | absorbed

# ---------------------------------------------------------------- playgrounds
cp = city_pts({'PLAYGROUND'})
# the same City asset entered twice (same name, < 20 m apart) -> one
keep = []
for p in cp:
    if any(q['NAME'] == p['NAME'] and math.hypot(q['x'] - p['x'], q['n'] - p['n']) < 20 for q in keep): continue
    keep.append(p)
n_city_dupes = len(cp) - len(keep); cp = keep
og_all = [o for o in osm if o['kind'] == 'playground']
# OSM playground nodes inside / beside a mapped outline are the same playground
outl = [o for o in og_all if o['g'].geom_type != 'Point']
otree = shapely.STRtree([o['g'] for o in outl])
og = outl + [o for o in og_all if o['g'].geom_type == 'Point' and not len(otree.query(o['g'], predicate='dwithin', distance=20))]
m, used = match(cp, og, MATCH_M)
playgrounds = []
for i, p in enumerate(cp):
    o = og[m[i][0]] if i in m else None
    own = {'CITY': 'City', 'SCHOOL BOARD': 'school'}.get(p['ASSET_OWNER'], 'other')
    playgrounds.append(dict(
        id=f"city:{p['GISID']}", name=title(p['NAME']), kind='playground', g=o['g'] if o and o['g'].geom_type != 'Point' else Point(p['x'], p['n']),
        has_outline=bool(o and o['g'].geom_type != 'Point'), x=p['x'], n=p['n'], owner=own,
        owner_basis=f"City ParksAndAmenities ASSET_OWNER={p['ASSET_OWNER']}" + (f"; {p['DETAILS'].lower()}" if p['DETAILS'] else ''),
        address=p['ADDRESS'], access='yes', source='City Open Data ParksAndAmenities' + (f" + OSM {o['id']}" if o else ''),
        osm_id=o['id'] if o else None, match_m=round(m[i][1], 1) if i in m else None, osm_hours=o['opening_hours'] if o else ''))
n_osm_only_private = 0
for j, o in enumerate(og):
    if j in used: continue
    own, basis = owner_by_place(o['g'])
    if o['operator']: basis += f"; OSM operator={o['operator']}"
    c = o['g'].representative_point()
    playgrounds.append(dict(
        id=o['id'], name=o['name'] or (f'Playground ({park_name(o["g"])})' if park_name(o['g']) else 'Playground (unnamed, OSM)'),
        kind='playground', g=o['g'], has_outline=o['g'].geom_type != 'Point', x=c.x, n=c.y, owner=own, owner_basis=basis, address=None,
        access=o['access'] or 'unknown', source=f"OSM {o['id']} only", osm_id=o['id'], match_m=None, osm_hours=o['opening_hours']))
    q = playgrounds[-1]
    if o['indoor'] == 'yes' or o['location'] == 'indoor' or re.search(r'\bindoor\b', o['name'], re.I):
        q.update(kind='indoor playground', access='customers', access_basis='inferred: indoor play business (OSM indoor tag or name)')
    # a City point with no outline 40-120 m away is probably the same playground placed at the school/park address: flagged, not merged
    near = [(math.hypot(r['x'] - c.x, r['n'] - c.y), r) for r in playgrounds if r['id'].startswith('city:') and not r['has_outline']]
    near = [t for t in near if t[0] <= 120]
    if near:
        dd, r = min(near, key=lambda t: t[0]); q['possible_same_as'] = {'id': r['id'], 'name': r['name'], 'distance_m': round(dd)}
    n_osm_only_private += q['access'] in ('private', 'no', 'customers')

# ---------------------------------------------------------------- eyes measures
parcels = list(csv.DictReader(open(f'{RD}/derived/parcel-estimates.csv', encoding='utf-8')))
px, pn = fwd(np.array([float(r['lon']) for r in parcels]), np.array([float(r['lat']) for r in parcels]))
res = np.array([float(r['residents'] or 0) for r in parcels]); jobs = np.array([float(r['jobs'] or 0) for r in parcels])
ppts = shapely.points(px, pn); ptree = shapely.STRtree(ppts)
del parcels

DEST_AMENITY = {'restaurant', 'fast_food', 'cafe', 'bar', 'pub', 'nightclub', 'ice_cream', 'food_court', 'biergarten', 'school', 'kindergarten',
                'childcare', 'college', 'university', 'library', 'community_centre', 'social_centre', 'social_facility', 'place_of_worship',
                'pharmacy', 'clinic', 'dentist', 'doctors', 'hospital', 'veterinary', 'bank', 'post_office', 'fuel', 'cinema', 'theatre',
                'arts_centre', 'marketplace', 'townhall', 'police', 'fire_station', 'car_wash', 'studio', 'music_school', 'driving_school',
                'language_school', 'events_venue', 'casino', 'courthouse', 'bureau_de_change', 'money_transfer', 'car_rental', 'internet_cafe'}
EVENING = {'restaurant', 'fast_food', 'bar', 'pub', 'nightclub', 'ice_cream', 'biergarten', 'cinema', 'theatre', 'arts_centre', 'events_venue',
           'casino', 'place_of_worship', 'hotel', 'motel', 'guest_house', 'hostel'}
DAYTIME = {'school', 'kindergarten', 'childcare', 'college', 'university', 'clinic', 'dentist', 'doctors', 'veterinary', 'bank', 'post_office',
           'townhall', 'courthouse', 'police', 'fire_station', 'social_facility', 'studio', 'music_school', 'driving_school', 'language_school'}
bx, bn, bcat, bband = [], [], [], []
for e in json.load(open(f'{RD}/places/osm-businesses-amenities.json'))['elements']:
    t = e.get('tags', {}); c = e.get('center') or e
    if 'lat' not in c: continue
    cat = band = None
    if t.get('shop') and t['shop'] not in ('vacant', 'no'): cat, band = f"shop={t['shop']}", 'allday'
    elif t.get('amenity') in DEST_AMENITY: cat = f"amenity={t['amenity']}"; band = 'evening' if t['amenity'] in EVENING else 'daytime' if t['amenity'] in DAYTIME else 'allday'
    elif t.get('office'): cat, band = f"office={t['office']}", 'daytime'
    elif t.get('craft'): cat, band = f"craft={t['craft']}", 'daytime'
    elif t.get('healthcare'): cat, band = f"healthcare={t['healthcare']}", 'daytime'
    elif t.get('tourism') in ('hotel', 'motel', 'guest_house', 'hostel', 'museum', 'gallery'): cat = f"tourism={t['tourism']}"; band = 'evening' if t['tourism'] in EVENING else 'allday'
    elif t.get('leisure') in ('fitness_centre', 'sports_centre', 'bowling_alley', 'amusement_arcade', 'dance'): cat, band = f"leisure={t['leisure']}", 'allday'
    if not cat: continue
    x, n = fwd(c['lon'], c['lat']); bx.append(float(x)); bn.append(float(n)); bcat.append(cat); bband.append(band)
btree = shapely.STRtree(shapely.points(bx, bn))

STREET = {'LOCAL', 'COLLECTOR', 'ARTERIAL', 'PRIVATE', 'SERVICE ROAD', 'NAMED ROW', 'GRAVEL', 'UNPAVED', None}
lines, deg = [], {}
for f in json.load(open(f'{RD}/infrastructure/road-centreline.geojson'))['features']:
    g = local(shape(f['geometry']), '26913'); lines.append(g)
    if f['properties']['ROAD_FUNC'] not in STREET: continue
    for part in getattr(g, 'geoms', [g]):
        c = part.coords
        if len(c) < 2: continue
        for q in (c[0], c[-1]):
            k = (round(q[0]), round(q[1])); deg[k] = deg.get(k, 0) + 1
inter = np.array([k for k, v in deg.items() if v >= 3], float)
itree = shapely.STRtree(shapely.points(inter[:, 0], inter[:, 1]))
rtree = shapely.STRtree(lines)
print(f'parcels {len(ppts)}, destinations {len(bx)}, street intersections {len(inter)} ({round(time.time() - t0)} s)', flush=True)

for p in playgrounds:
    g = p['g']
    near = ptree.query(g, predicate='dwithin', distance=R_EYES)
    p['m_residents'] = float(res[near].sum()); p['m_jobs'] = float(jobs[near].sum())
    dn = [i for i in ptree.query(g, predicate='dwithin', distance=R_DOOR) if res[i] > 0]
    facing = backing = 0
    if dn:
        segs = [LineString(shapely.ops.nearest_points(ppts[i], g)) if ppts[i].distance(g) > 0 else None for i in dn]
        for s in segs:
            if s is None or s.length < 1: backing += 1; continue
            if len(rtree.query(s, predicate="intersects")): facing += 1
            else: backing += 1
    p['m_doors_facing'], p['m_doors_backing'] = facing, backing
    p['m_doors'] = facing + 0.5 * backing
    bi = btree.query(g, predicate='dwithin', distance=R_EYES)
    cats = {bcat[i] for i in bi}; bands = {bband[i] for i in bi}
    p['m_dest_count'], p['m_dest_categories'], p['m_dest_bands'] = len(bi), len(cats), sorted(bands)
    p['m_uses'] = len(cats) + len(bands)
    ctr = Point(p['x'], p['n'])
    ni = len(itree.query(ctr, predicate='dwithin', distance=R_EYES))
    p['m_intersections'] = ni; p['m_connectivity'] = ni / (math.pi * (R_EYES / 1000) ** 2)

public = [p for p in playgrounds if p['access'] not in ('private', 'no', 'customers')]
P = {}
for k in WEIGHTS:
    P[k] = pct([p[f'm_{k}'] for p in playgrounds], [p[f'm_{k}'] for p in public])
eyes = sum(WEIGHTS[k] * P[k] for k in WEIGHTS)
erank = pct(eyes, eyes[[i for i, p in enumerate(playgrounds) if p in public]])
for i, p in enumerate(playgrounds):
    p['eyes'] = round(float(eyes[i]), 3); p['eyes_rank'] = round(float(erank[i]), 3)
    p['eyes_parts'] = {
        'residents_150m': round(p['m_residents'], 1), 'jobs_150m': round(p['m_jobs'], 1),
        'doors_60m': {'facing_across_street': p['m_doors_facing'], 'backing_on': p['m_doors_backing'], 'weighted': p['m_doors']},
        'destinations_150m': {'count': p['m_dest_count'], 'categories': p['m_dest_categories'], 'time_bands': p['m_dest_bands'], 'mix_score': p['m_uses']},
        'intersections_150m': p['m_intersections'], 'intersections_per_km2': round(p['m_connectivity'], 1),
        'percentiles': {k: round(float(P[k][i]), 3) for k in WEIGHTS}}
    p['kids_peak'] = round(KIDS_BASE + KIDS_K * p['eyes'], 1)

# ---------------------------------------------------------------- spray pads, pools, rinks
def place_items(pts, feats, kind, radius, extra):
    m, _ = match(pts, feats, radius); out = []
    for i, p in enumerate(pts):
        o = feats[m[i][0]] if i in m else None
        g = o['g'] if o and o['g'].geom_type != 'Point' else None
        it = dict(id=f"city:{p['GISID']}", name=title(p['NAME']), kind=kind, x=p['x'], n=p['n'], g=g,
                  owner={'CITY': 'City', 'SCHOOL BOARD': 'school'}.get(p['ASSET_OWNER'], 'other'), address=p['ADDRESS'],
                  source='City Open Data ParksAndAmenities' + (f" + OSM {o['id']} outline" if g is not None else ''))
        it.update(extra(p)); out.append(it)
    return out

SPRAY_HOURS = {'text': 'daily 9 a.m. to 8 p.m.', 'open': '09:00', 'close': '20:00', 'estimated': False, 'source': HOURS_SOURCES['pools']}
spraypads = place_items(city_pts({'SPRAYPAD'}), osm_of({'spraypad', 'waterpark'}), 'spray pad', 60, lambda p: dict(
    season='summer', season_text='typically late May to September; opened May 22 in 2026, weather permitting',
    season_source=HOURS_SOURCES['pools'], hours=SPRAY_HOURS, cost='free'))

OUT_POOL = {  # regina.ca, read 2026-12-21 (2026 season)
    'BUFFALO MEADOWS': dict(cost='free', last_day_2026='2026-09-07, closes 5 p.m.'),
    'MAPLE LEAF': dict(cost='free', last_day_2026='2026-09-07, closes 5 p.m.'),
    'MASSEY': dict(cost='admission', last_day_2026='2026-09-07, closes 5 p.m.'),
    'REGENT POOL PARK': dict(cost='admission', last_day_2026='2026-09-06, closes 8 p.m.'),
    'WASCANA': dict(cost='admission', last_day_2026='2026-09-20, closes 8 p.m.', capacity=800,
                    hours={'text': 'daily 7 a.m. to 8 p.m. (June 9 to Sept 7, 2026); daily 10 a.m. to 6 p.m. (Sept 8 to 20)',
                           'open': '07:00', 'close': '20:00', 'estimated': False, 'source': HOURS_SOURCES['wascana']})}
IN_POOL = {  # facility hours from each centre's page (swim times vary by the centre's daily schedule)
    'REGINA SPORTPLEX': ('Lawson Aquatic Centre (Regina Sportplex)', 'Mon-Fri 5:30 a.m.-9:30 p.m.; Sat-Sun 7 a.m.-8 p.m.; stat holidays 9 a.m.-7 p.m.', '05:30', '21:30', 'sportplex'),
    'NORTHWEST LEISURE CENTRE': (None, 'Mon-Fri 8 a.m.-8:30 p.m.; Sat-Sun 9 a.m.-8:30 p.m.; stat holidays 12-6 p.m.', '08:00', '20:30', 'nwlc'),
    'SANDRA SCHMIRLER LEISURE CENTRE': (None, 'Mon-Fri 6 a.m.-9:30 p.m.; Sat-Sun 9 a.m.-8:30 p.m.; stat holidays 12-6 p.m.', '06:00', '21:30', 'sslc')}
def out_pool(p):
    d = OUT_POOL.get(p['NAME'], {})
    h = d.get('hours') or {'text': 'not published off-season; daytime to early evening assumed', 'open': '12:00', 'close': '20:00', 'estimated': True,
                           'basis': 'each pool posts a daily schedule (recreation.regina.ca) only in season; 2026 final days closed at 5 or 8 p.m.'}
    return dict(kind='outdoor pool', season='summer', season_text='typically early June to September, weather-dependent; closes below 14 C, in steady rain or lightning',
                season_source=HOURS_SOURCES['pools'], hours=h, cost=d.get('cost'), last_day_2026=d.get('last_day_2026'),
                **({'capacity': d['capacity']} if 'capacity' in d else {}))
pool_feats = osm_of({'pool', 'waterpark'})
pools = place_items(city_pts({'OUTDOOR POOL'}), pool_feats, 'outdoor pool', 80, out_pool)
def in_pool(p):
    nm, txt, o, c, src = IN_POOL[p['NAME']]
    return dict(kind='indoor pool', season='year', hours={'text': txt + ' (facility hours; swim times vary)', 'open': o, 'close': c,
                                                          'estimated': False, 'source': HOURS_SOURCES[src]}, **({'name': nm} if nm else {}))
pools += place_items(city_pts({'INDOOR POOL'}), [], 'indoor pool', 0, in_pool)

rinks = []
for f in json.load(open(f'{G}/events/rinks.geojson'))['features']:
    p = f['properties']
    if p['kind'] == 'shelter': continue      # shelters are the warm-up huts at rink sites; their status/hours are on each rink
    x, n = fwd(*f['geometry']['coordinates'])
    arena = p['kind'] == 'indoor arena'
    sched = p.get('supervised_shelter_schedule')
    rinks.append(dict(
        id=f"city:{p['gisid']}" if p.get('gisid') else f"rink:{re.sub(r'[^a-z]+', '-', p['name'].lower())}", name=title(p['name']), kind=p['kind'],
        x=float(x), n=float(n), g=None, owner='City' if (p.get('owner') or 'CITY') == 'CITY' else 'other', address=p.get('address'),
        season='winter', season_text='indoor arena: ice season assumed (fall to spring), not checked per arena' if arena else
        'outdoor ice, roughly December to early March, weather-dependent',
        hours={'text': 'bookings and public skates vary; not collected', 'estimated': True, 'open': None, 'close': None} if arena else
        ({'text': f'supervised shelter: {sched}', 'estimated': False, 'source': p.get('status_source'),
          'note': 'rink surface itself is outdoors and unlocked; shelter hours are when staff are on site'} if sched else
         dict(DAYLIGHT, text='daylight (no supervised shelter hours posted)', basis='outdoor rink without posted shelter hours')),
        status=p.get('status'), status_by_type=p.get('status_by_type'), status_fetched_at=p.get('fetched_at'),
        community_association=p.get('community_association'), source=p.get('geometry_source') + (f" + status {p['status_source']}" if p.get('status_source') else '')))

# ---------------------------------------------------------------- output
def emit(it, play=False):
    lo, la = lonlat(it['x'], it['n'])
    g = it.get('g')
    o = {'id': it['id'], 'name': it['name'], 'kind': it['kind'], 'lon': lo, 'lat': la,
         'polygon': ring(g) if g is not None and (not play or it['has_outline']) else None,
         'owner': it['owner']}
    for k in ('owner_basis', 'address', 'access', 'access_basis', 'possible_same_as', 'source', 'osm_id', 'match_m', 'season', 'season_text', 'season_source', 'hours', 'cost',
              'last_day_2026', 'capacity', 'status', 'status_by_type', 'status_fetched_at', 'community_association'):
        if k in it and it[k] not in (None, ''): o[k] = it[k]
    if play:
        o['season'] = 'year'
        o['season_text'] = 'no seasonal closure posted; mostly used May to October'
        o['hours'] = dict(DAYLIGHT, **({'osm_opening_hours': it['osm_hours']} if it['osm_hours'] else {}))
        if it['owner'] == 'school': o['hours']['note'] = 'school ground: used by the school at recess on school days'
        o['eyes'], o['eyes_rank'], o['eyes_parts'] = it['eyes'], it['eyes_rank'], it['eyes_parts']
        o['kids_peak'] = it['kids_peak']; o['kids_peak_is_assumption'] = True
    return o

out_play = sorted((emit(p, True) for p in playgrounds), key=lambda o: -o['eyes'])
pub = [o for o in out_play if o['access'] not in ('private', 'no', 'customers') and 'possible_same_as' not in o]
brief = lambda o: {'name': o['name'], 'id': o['id'], 'owner': o['owner'], 'address': o.get('address'), 'eyes': o['eyes'], 'kids_peak': o['kids_peak']}
top, bottom = [brief(o) for o in pub[:10]], [brief(o) for o in pub[-10:]]
n_city = sum(1 for p in playgrounds if p['id'].startswith('city:'))
counts = {
    'playgrounds': len(out_play), 'playgrounds_city_points': n_city, 'playgrounds_city_with_osm_outline': sum(1 for p in playgrounds if p['id'].startswith('city:') and p['has_outline']),
    'playgrounds_city_duplicate_points_merged': n_city_dupes, 'playgrounds_osm_only': len(out_play) - n_city,
    'playgrounds_osm_only_private_or_customers': n_osm_only_private,
    'playgrounds_osm_only_possible_duplicates': sum(1 for p in playgrounds if 'possible_same_as' in p), 'osm_playground_features': len(og_all),
    'playgrounds_by_owner': {k: sum(1 for o in out_play if o['owner'] == k) for k in ('City', 'school', 'other')},
    'pools': len(pools), 'pools_with_outline': sum(1 for p in pools if p['g'] is not None),
    'spraypads': len(spraypads), 'spraypads_with_outline': sum(1 for p in spraypads if p['g'] is not None), 'rinks': len(rinks)}
notes = {
    'built': time.strftime('%Y-%m-%dT%H:%M:%S'),
    'counts': counts,
    'dedupe': f'A City playground point inside an OSM playground outline or within {MATCH_M:.0f} m of it is the same playground (greedy nearest one-to-one; '
              'other OSM outlines within 40 m of a matched point are treated as parts of it). City points with the same name < 20 m apart are one. '
              'OSM playground nodes within 20 m of an OSM outline are dropped. An OSM-only playground with an outline-less City point 40-120 m away is kept but flagged possible_same_as (not merged).  OSM features tagged playground=splash_pad are spray pads, not playgrounds. '
              'Pools/spray pads take an OSM outline within 80/60 m (public access only). Only features inside the City ward boundary are kept.',
    'eyes_formula': 'eyes = 0.30 p(R) + 0.25 p(D) + 0.15 p(J) + 0.15 p(B) + 0.15 p(C); p() = mid-rank percentile among public playgrounds. '
                    'R residents of parcels within 150 m; D residential parcels within 60 m (1 if the line to the playground crosses a street, 0.5 if not); '
                    'J jobs within 150 m; B distinct OSM destination categories within 150 m + number of time-of-day bands they cover (daytime/all-day/evening); '
                    'C street intersections (3+ centreline segments meeting) per km2 within 150 m of the centre. eyes_rank = eyes as a percentile.',
    'kids_peak': f'kids_peak = {KIDS_BASE} + {KIDS_K} x eyes. ASSUMPTION for animation only: not calibrated against any count of Regina playground users.',
    'jacobs': [
        'Ch. 2 (The uses of sidewalks: safety): safety comes from "eyes on the street", people who are there for their own reasons and watch casually.',
        'Ch. 4 (The uses of sidewalks: assimilating children): children are better supervised on lively sidewalks than in set-apart play areas; '
        'they need an "unspecialized outdoor home base" close to home (paraphrase plus a short quote).',
        'Ch. 5 (The uses of neighborhood parks): parks do not make neighbourhoods; a park is used when the district around it mixes uses that bring '
        'different people past it at different times of day, and isolated parks go empty and become unsafe (paraphrase).'],
    'top_10_eyes': top, 'top_bottom_rule': 'public playgrounds only, OSM-only possible duplicates left out', 'bottom_10_eyes': bottom,
    'sources': {'city_amenities': 'City of Regina Open Data ParksAndAmenities', 'rinks': 'regina.ca/rinks via events/rinks.geojson',
                'osm': '© OpenStreetMap contributors, ODbL', 'residents_jobs': 'regina-data derived/parcel-estimates.csv (fiscal model v41)',
                'streets': 'City road centreline', 'hours': HOURS_SOURCES, 'hours_read': '2026-12-21'},
    'caveats': [
        'Residents and jobs are modelled per parcel (census blocks / floor area), not counted; parcels are counted by their inside point, so a big parcel at the edge may fall in or out of a radius.',
        'Front doors are residential parcels, not doors or windows: an apartment block counts once, and "facing" is inferred from whether a straight line to the playground crosses a street centreline (back lanes are not in the centreline, so a house across a lane counts as backing on).',
        'OSM business coverage in Regina is thin (about 2,500 named features for the city), so the use-mix measure under-counts, unevenly by neighbourhood; time-of-day bands come from the category, not opening_hours.',
        'Jobs near school playgrounds include the school staff themselves, which is Jacobs-consistent in school hours only.',
        'Distances are straight-line, not walking routes; rail lines, arterials and fences that cut a playground off are not modelled.',
        'OSM-only playgrounds may be private (daycares, apartment and church yards); owner for them comes from the City parks layer and is a guess. Those tagged access=private/customers are kept but excluded from the percentile reference and the top/bottom lists.',
        'Playground hours are not posted; "daylight" is an estimate. Outdoor pool daily hours other than Wascana were not available off-season. Arena seasons are assumed.',
        'Rink status is a snapshot from the time events/rinks.geojson was built (see status_fetched_at).',
        'PARK WATER FEATURE assets (fountains, waterfalls) are not spray pads and are left out.'],
}
os.makedirs(f'{G}/halo', exist_ok=True)
json.dump({'playgrounds': out_play, 'pools': [emit(p) for p in pools], 'spraypads': [emit(p) for p in spraypads], 'rinks': [emit(p) for p in rinks],
           'notes': notes}, open(f'{G}/halo/recreation.json', 'w'), indent=1, ensure_ascii=False)
print(json.dumps(counts, indent=1))
print('top 10:'); [print(f"  {o['eyes']:.3f}  {o['name']} ({o['owner']}, {o['address']})") for o in top]
print('bottom 10:'); [print(f"  {o['eyes']:.3f}  {o['name']} ({o['owner']}, {o['address']})") for o in bottom]
print(f'done in {round(time.time() - t0)} s')
