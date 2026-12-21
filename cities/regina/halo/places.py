"""
Where each religious congregation in the CRA list actually gathers.

CRA gives mailing addresses (sometimes a treasurer's house or a PO box). The building comes from OpenStreetMap: places of
worship (amenity=place_of_worship) and named church buildings, matched to the charity by name. Order of trust:
  osm-poi / osm-building   name match to a mapped place of worship (score >= 0.75, the mailing address within 300 m adding 0.2), never across traditions
  mailing                  the charity's geocoded street address, when the tax roll says it is not a home (place_name holds its class)
  mailing-unverified       the address is not in the tax roll (often exempt church land): mapped, flagged for checking
  none-home-address        the mailing address is a home (Residential/Condominium/Multi-Residential): never mapped
  none                     PO box or no address: left off the map, listed for hand placement
  hand / hand-halo-only    placed by hand (overrides.csv; private_overrides.csv for homes: no pin, neighbourhood centre >= 400 m away)

  CITY=regina python places.py <G>      writes <G>/halo/congregations.csv and congregations_review.csv
"""
import csv, os, pickle, re, sys
from difflib import SequenceMatcher
import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '../../../tools/bake'))
from geo import fwd, inv  # noqa: E402

G = sys.argv[1]; H = f'{G}/halo'
rows = list(csv.DictReader(open(f'{H}/charities_regina_religious.csv', encoding='utf-8')))
L = pickle.load(open(f'{G}/osm/layers.pkl', 'rb'))

STOP = {'the', 'of', 'in', 'inc', 'regina', 'church', 'parish', 'congregation', 'corporation', 'corp', 'society', 'saskatchewan',
        'sask', 'and', 'ltd', 'canada', 'a', 'chruch', 'paroisse', 'la', 'incorporated', 'association'}
# a match that names two different traditions is wrong, however alike the rest of the name ("St Mary's" Anglican vs Catholic)
DENOM = {'anglican': 'anglican', 'catholic': 'catholic', 'rc': 'catholic', 'roman': 'catholic', 'lutheran': 'lutheran',
         'united': 'united', 'baptist': 'baptist', 'presbyterian': 'presbyterian', 'alliance': 'alliance', 'mennonite': 'mennonite',
         'pentecostal': 'pentecostal', 'apostolic': 'apostolic', 'orthodox': 'orthodox', 'adventist': 'adventist', 'methodist': 'methodist',
         'reformed': 'reformed', 'islamic': 'islam', 'mosque': 'islam', 'masjid': 'islam', 'synagogue': 'judaism', 'jewish': 'judaism',
         'christ': None, 'community': None}
def denoms(s): return {DENOM[w] for w in norm(s) if DENOM.get(w)}
GENERIC = set(DENOM) | {'st', 'evangelical', 'assembly', 'fellowship', 'ministries', 'ministry', 'centre', 'center', 'association',
                        'church', 'cathedral', 'chapel', 'temple', 'christian', 'to', 'all', 'free', 'gospel', 'international', 'ang'}
def distinct(s): return {w for w in norm(s) if w not in GENERIC}
def norm(s):
    s = (s or '').lower().replace('&', ' and ').replace('’', "'")
    s = re.sub(r"\bst\.?\b|\bsaint\b|\bste\b", 'st', s); s = re.sub(r"[^a-z0-9 ]", ' ', s)
    return [w for w in s.split() if w not in STOP]
def score(a, b):
    A, B = norm(a), norm(b)
    if not A or not B: return 0.0
    da, db = denoms(a), denoms(b)
    if da and db and not (da & db): return 0.0
    ta, tb = distinct(a), distinct(b)
    if ta and not (ta & tb) and not any(t in ''.join(B) for t in ta):
        return 0.0                               # "First Baptist" is not "Faith Baptist": a name's own words must meet ("North view" may)
    ja = len(set(A) & set(B)) / len(set(A) | set(B))
    return max(ja, SequenceMatcher(None, ' '.join(A), ' '.join(B)).ratio() * 0.9)

# candidate buildings: OSM places of worship, and church-like named buildings
cands = [(x[4], float(x[0]), float(x[1]), 'osm-poi') for x in L['poi'] if x[2] == 'amenity' and x[3] == 'place_of_worship' and x[4]]
for g, t, nm, *_ in L.get('osm_building', []):
    if nm and (t in ('church', 'cathedral', 'chapel', 'mosque', 'synagogue', 'temple', 'religious') or re.search(r'church|cathedral|chapel|parish|mosque|masjid|synagogue|temple|gurdwara|kingdom hall|tabernacle', nm, re.I)):
        c = g.representative_point(); cands.append((nm, c.x, c.y, 'osm-building'))

# each mapped building goes to the charity that matches it best
claim = {}
for r in rows:
    names = [r['operating_name'], r['legal_name']]
    mx = mn = None
    if r.get('lon') and r.get('lat'): mx, mn = (float(v) for v in fwd(float(r['lon']), float(r['lat'])))
    for k, (nm, x, n, kind) in enumerate(cands):
        s0 = max(score(a, nm) for a in names)
        if s0 == 0: continue
        if mx is not None and np.hypot(x - mx, n - mn) < 300: s0 += 0.2
        if s0 >= 0.75 and s0 > claim.get(k, (0, None))[0]: claim[k] = (s0, r['bn'])
owner = {k: bn for k, (_, bn) in claim.items()}

# a mailing address that is someone's home is never mapped: the tax roll says what kind of property it is
SUF = {'STREET': 'ST', 'AVENUE': 'AVE', 'CRESCENT': 'CRES', 'DRIVE': 'DR', 'ROAD': 'RD', 'BOULEVARD': 'BLVD', 'PLACE': 'PL',
       'COURT': 'CRT', 'BAY': 'BAY', 'LANE': 'LANE', 'TERRACE': 'TERR', 'WAY': 'WAY', 'EAST': 'E', 'WEST': 'W', 'NORTH': 'N', 'SOUTH': 'S'}
def ordinal(n):
    n_ = int(n); return n + ('TH' if 10 <= n_ % 100 <= 20 else {1: 'ST', 2: 'ND', 3: 'RD'}.get(n_ % 10, 'TH'))
def addr_key(a):
    """One spelling for an address: '808 Assiniboine Ave E' and the City's '808 E ASSINIBOINE AVENUE' meet; '12 Ave' is '12TH AVE'."""
    w = [SUF.get(x, x) for x in re.sub(r'[^A-Z0-9 ]', ' ', (a or '').upper()).split()]
    if len(w) > 2 and w[-1] in ('E', 'W', 'N', 'S') and w[0].isdigit(): w = [w[0], w[-1]] + w[1:-1]   # trailing direction
    w = [ordinal(x) if i > 0 and x.isdigit() and not (i == 1 and len(w) > 2 and w[2].isdigit()) else x for i, x in enumerate(w)]
    return ' '.join(w)
KIND = {}
for t in csv.DictReader(open(os.path.expanduser('~/regina-data/property/tax-roll-2026.csv'), encoding='utf-8')):
    KIND.setdefault(addr_key(t['address'] or t['input_address']), t['property_class'] or '')
def home(a):
    k = KIND.get(addr_key(a))
    return k is not None and bool(re.match(r'(Residential|Condominium|Multi-Residential) \(100', k)), k

# placed by hand: overrides.csv (public buildings, pinned) and <G>/halo/private_overrides.csv (kept out of git: groups that
# meet in a home). A 'halo-only' place is never pinned; its halo is centred on its neighbourhood and at least 400 m from
# the house, so the glow sits in the right part of the city without pointing at it.
import json
from shapely.geometry import shape, Point
AP = {}
for a in csv.DictReader(open(os.path.expanduser('~/regina-data/property/address-points-with-vacancy.csv'), encoding='utf-8-sig')):
    AP.setdefault(addr_key(a['FULLADDRESS']), (float(a['LONGITUDE']), float(a['LATITUDE'])))
DA = [(shape(f['geometry']), f['properties']) for f in json.load(open(os.path.expanduser('~/regina-data/boundaries/census-dissemination-areas-2021.geojson')))['features']]
from rasterio.warp import transform as rtransform
def da_centre(lon, lat):
    (ux,), (uy,) = rtransform('EPSG:4326', 'EPSG:26913', [lon], [lat]); p = Point(ux, uy)   # the areas are in UTM 13N
    for g, pr in DA:
        if g.contains(p):
            c = g.representative_point(); (clon,), (clat,) = rtransform('EPSG:26913', 'EPSG:4326', [c.x], [c.y]); return clon, clat
    return None
AREAS = [(shape(f['geometry']), f['properties']['name']) for f in json.load(open(os.path.join(os.path.dirname(__file__), '..', 'areas.geojson')))['features']]
MIN_AWAY = 400.0
def away(ll):
    """A home that hosts a group: the halo is centred on its neighbourhood, and never within MIN_AWAY metres of the house."""
    hx, hn = (float(v) for v in fwd(*ll)); p = Point(*ll)
    c = next((g.representative_point() for g, _ in AREAS if g.contains(p)), None)
    cx, cn = (float(v) for v in fwd(c.x, c.y)) if c is not None else (hx + MIN_AWAY, hn)
    d = float(np.hypot(cx - hx, cn - hn))
    if d < MIN_AWAY:
        ux, un = ((cx - hx) / d, (cn - hn) / d) if d > 1 else (1.0, 0.0)
        cx, cn = hx + ux * MIN_AWAY, hn + un * MIN_AWAY
    return tuple(float(v) for v in inv(cx, cn))
BYSTREET = {}
for k, ll in AP.items():
    m_ = re.match(r'(\d+) (.+)$', k)
    if m_: BYSTREET.setdefault(m_.group(2), []).append((int(m_.group(1)), ll))
PARCEL = {}
for l in open(os.path.expanduser('~/regina-data/boundaries/parcels-2025.geojsonl'), encoding='utf-8'):
    f_ = json.loads(l); a_ = (f_['properties'].get('address') or '').lstrip('#0123456789 ') if (f_['properties'].get('address') or '').startswith('#') else f_['properties'].get('address')
    if a_: c_ = shape(f_['geometry']).representative_point(); PARCEL.setdefault(addr_key(a_), (c_.x, c_.y))
# buildings whose addresses the City's files lack: address -> the building's point (address_aliases.csv)
KNOWN = {}
_ka = os.path.join(os.path.dirname(__file__), 'address_aliases.csv')
if os.path.exists(_ka):
    for a in csv.DictReader(open(_ka, encoding='utf-8')): KNOWN[addr_key(a['address'])] = (float(a['lon']), float(a['lat']))
def geocode(addr):
    """The City's address point, else its parcel; if the number is missing, between its same-side neighbours on the block."""
    a0 = re.sub(r',.*$', '', re.sub(r'^(unit|suite|#)\s*\S+\s*[-,]?\s*', '', (addr or '').strip(), flags=re.I))
    a0 = re.sub(r'^(\d+)\s*-\s*(?=\d+(st|nd|rd|th)\b)', r'\1 ', a0, flags=re.I)   # "3540 - 6th Avenue": number, then a numbered street
    a0 = re.sub(r'^\d+\s*-\s*(?=\d+\s)', '', a0)                                   # "200 - 2151 Scarth": unit, then the number
    k = addr_key(a0)
    k = re.sub(r'^(\d+)\s*-\s*(\d+)', r'\2', k)                   # "102-1234 SMITH ST" -> 1234 SMITH ST
    k = re.sub(r'\s+(UNIT|SUITE|STE|BAY)\s+\S+$', '', k)             # "1950 BROAD ST UNIT 200" -> 1950 BROAD ST
    if k in KNOWN: return KNOWN[k], 'known-building'
    m0 = re.match(r'(\d+) (?![NESW] )(.+)$', k)
    for kk in [k] + ([f'{m0.group(1)} {d} {m0.group(2)}' for d in 'NESW'] if m0 else []):   # the City may add a direction
        if kk in AP: return AP[kk], 'exact' if kk == k else 'exact-direction'
        if kk in PARCEL: return PARCEL[kk], 'parcel'
    for kk in [k] + ([re.sub(r'^(\d+) ([NESW]) (.+)$', r'\1 \3 \2', k)] if re.match(r'^\d+ [NESW] ', k) else []):
        ll, how = city_locator(kk)                       # the City's own live address locator (newer than its open-data file);
        if ll: return ll, how                            # north-side streets take their direction last ("2ND AVE N")
    if m0:
        for d in 'NESW':
            ll, how = geocode_block(f'{m0.group(1)} {d} {m0.group(2)}')
            if ll: return ll, how
    return geocode_block(k)
LOC_URL = 'https://opengis.regina.ca/arcgis/rest/services/Locators/AddressLocator/GeocodeServer/findAddressCandidates'
LOC_CACHE = f'{H}/city_locator_cache.json'
_lc = json.load(open(LOC_CACHE)) if os.path.exists(LOC_CACHE) else {}
def city_locator(k):
    """An exact (score 100) match from the City of Regina's public AddressLocator; answers cached."""
    if k not in _lc:
        import urllib.parse, urllib.request, time
        q = urllib.parse.urlencode({'Street': k, 'outSR': 4326, 'f': 'json'})
        try:
            with urllib.request.urlopen(urllib.request.Request(f'{LOC_URL}?{q}', headers={'User-Agent': 'open-data-client/1.0'}), timeout=20) as r_:
                d = json.load(r_)
            c = [x for x in d.get('candidates', []) if x.get('score', 0) >= 100]
            _lc[k] = [c[0]['location']['x'], c[0]['location']['y']] if c else None
        except Exception: return None, ''
        time.sleep(0.5); json.dump(_lc, open(LOC_CACHE, 'w'))
    return (tuple(_lc[k]), 'city-locator') if _lc[k] else (None, '')
def geocode_block(k):
    m_ = re.match(r'(\d+) (.+)$', k)
    if not m_: return None, ''
    num, st = int(m_.group(1)), m_.group(2); side = [(n_, ll) for n_, ll in BYSTREET.get(st, []) if n_ % 2 == num % 2 and abs(n_ - num) < 100]
    lo = max((t for t in side if t[0] < num), default=None); hi = min((t for t in side if t[0] > num), default=None)
    if not lo or not hi: return None, ''
    f = (num - lo[0]) / (hi[0] - lo[0])
    return (lo[1][0] + (hi[1][0] - lo[1][0]) * f, lo[1][1] + (hi[1][1] - lo[1][1]) * f), 'interpolated'
OVR = {}
for path in (os.path.join(os.path.dirname(__file__), 'overrides.csv'), f'{H}/private_overrides.csv'):
    if os.path.exists(path):
        for o in csv.DictReader(open(path, encoding='utf-8')): OVR[o['bn']] = o

RULES = json.load(open(os.path.join(os.path.dirname(__file__), 'rules.json')))
# where each organization was found to gather, by web search (<G>/halo/lookup/batch*_found.csv: address, kind, source)
import glob
FOUND = {}
for path in sorted(glob.glob(f'{H}/lookup/batch*_found.csv')):
    for o in csv.DictReader(open(path, encoding='utf-8')): FOUND[o['bn']] = o
PIN_KINDS = {'own_building', 'rents_church', 'rents_school', 'rents_other_public', 'office_only'}
GONE_KINDS = {'outside_regina', 'closed', 'online_only'}
def legal(r): return (r['legal_name'] or '').upper().strip()
def halo_weight(r):
    name = r['operating_name'] or r['legal_name']
    if name in RULES['secular_in_religious_category'] or r['legal_name'] in RULES['secular_in_religious_category']: return RULES['weights']['secular'], 'secular'
    if re.search(RULES['schools']['category_pattern'], f"{r['category_desc']} {r['sub_category_desc']}", re.I): return RULES['weights']['school'], 'school'
    faith = r['inclusion_basis'] != 'faith_based_flag_only' or r['faith_based_non_religious_category_flag'] == 'Y'
    return (RULES['weights']['faith'], 'faith') if faith else (RULES['weights']['secular'], 'secular')

out, review = [], []
for r in rows:
    religious = r['inclusion_basis'] != 'faith_based_flag_only'
    names = [r['operating_name'], r['legal_name']]
    mx = mn = None
    if r.get('lon') and r.get('lat'):
        mx, mn = (float(v) for v in fwd(float(r['lon']), float(r['lat'])))
    best = (0.0, None)
    for k, (nm, x, n, kind) in enumerate(cands):
        if owner.get(k, r['bn']) != r['bn']: continue
        s = max(score(a, nm) for a in names)
        if s == 0: continue
        if mx is not None and np.hypot(x - mx, n - mn) < 300: s += 0.2
        if s > best[0]: best = (s, (nm, x, n, kind))
    s, c = best
    if c and s >= 0.75:
        method, x, n, place = c[3], c[1], c[2], c[0]
    elif mx is not None and r.get('mailing_is_po_box_or_rural_route') != 'Y':
        is_home, kind = home(r['address_line_1'])
        if is_home: method, x, n, place = 'none-home-address', None, None, ''
        else: method, x, n, place = 'mailing' if kind is not None else 'mailing-unverified', mx, mn, (kind or '')
    else:
        method, x, n, place = 'none', None, None, ''
    fnd = FOUND.get(r['bn']); src_url = ''
    if fnd and not OVR.get(r['bn']):
        if fnd['kind'] in PIN_KINDS and fnd.get('found_address'):
            ll, how = geocode(fnd['found_address'])
            if ll: x, n = (float(v) for v in fwd(*ll)); method, place, src_url = f"web-{fnd['kind']}", fnd.get('venue_name') or fnd['found_address'], fnd.get('source_url', '')
            else: print('found address not geocoded:', r['operating_name'] or r['legal_name'], '|', fnd['found_address'])
        elif fnd['kind'] == 'home':
            nb = next((g.representative_point() for g, nm_ in AREAS if nm_.lower() in (fnd.get('note') or '').lower()), None)
            if nb is not None: x, n = (float(v) for v in fwd(nb.x, nb.y)); method, place = 'web-home-halo-only', ''
            else: x = n = None; method, place = 'web-home-not-mapped', ''
        elif fnd['kind'] in GONE_KINDS: x = n = None; method, place = f"off-map-{fnd['kind']}", ''
    o = OVR.get(r['bn'])
    if o:
        ll, how = ((float(o['lon']), float(o['lat'])), 'given') if o.get('lon') else geocode(o['address'])
        if not ll: print('override address not found:', o['name'])
        elif how == 'interpolated': print('override address interpolated on its block:', o['name'])
        if ll and o['mode'] == 'halo-only':
            ll = away(ll); method, place = 'hand-halo-only', ''
        elif ll: method, place = 'hand', o['address'].title()
        if ll: x, n = (float(v) for v in fwd(*ll))
    lon, lat = (inv(x, n) if x is not None else (None, None))
    w, basis = halo_weight(r)
    held = next((v for k, v in RULES['held'].items() if legal(r).startswith(k[:40])), '')
    off = next((v for k, v in RULES['off_map'].items() if legal(r).startswith(k[:30])), '')
    if off: method, lon, lat = 'off-map', None, None
    ft = float(r.get('fulltime_compensated_positions') or 0); pt = float(r.get('parttime_employees') or 0)
    if pt > RULES['service']['parttime_max']: pt = 0.0                     # a typed dollar figure, e.g. 85,014 part-time staff
    nm_all = f"{r['operating_name']} {r['legal_name']}"
    # a congregation: in CRA's congregation categories (0030-0060) unless its name says it is a service, foundation or office;
    # in 'Support of Religion' and the like (0070-0090) only if its name says it is a congregation
    cong_cat = r['category_code'] in ('0030', '0040', '0050', '0060')
    if r['inclusion_basis'] == 'faith_based_flag_only' or basis != 'faith': congregation = False
    elif cong_cat: congregation = not re.search(RULES['service']['service_words'], nm_all, re.I)
    else: congregation = bool(re.search(RULES['service']['congregation_words'], nm_all, re.I))
    sub = f"{r['category_desc']} {r['sub_category_desc']}"
    org_type = 'congregation' if congregation else 'service'
    service_hours = '' if congregation else ('always' if re.search(RULES['service']['residential_pattern'], sub + ' ' + nm_all, re.I) else 'weekday')
    rec = {'bn': r['bn'], 'halo_weight': w, 'halo_basis': basis, 'org_type': org_type, 'service_hours': service_hours, 'staff_ft': ft, 'staff_pt': pt, 'size_spend': r.get(RULES['size']['basis']) or r.get('total_expenditures', ''),
           'held': held, 'source_url': src_url, 'name': r['operating_name'] or r['legal_name'], 'religious': 'Y' if religious else 'N',
           'category': r['sub_category_desc'] or r['category_desc'], 'denomination_hint': r.get('denomination_hint_from_name', ''),
           'secular_note': r.get('secular_org_in_religious_category_note', ''),
           'total_expenditures': r.get('total_expenditures', ''), 'total_revenue': r.get('total_revenue', ''),
           'place_method': method, 'place_name': place, 'match_score': round(s, 2) if c else '',
           'lon': round(float(lon), 6) if lon is not None else '', 'lat': round(float(lat), 6) if lat is not None else ''}
    out.append(rec)
    if method != 'osm-poi' and method != 'osm-building':
        review.append({**rec, 'best_candidate': c[0] if c else '', 'mailing_address': r['address_line_1']})

cols = list(out[0].keys())
with open(f'{H}/congregations.csv', 'w', newline='', encoding='utf-8') as f:
    w = csv.DictWriter(f, cols); w.writeheader(); w.writerows(out)
with open(f'{H}/congregations_review.csv', 'w', newline='', encoding='utf-8') as f:
    w = csv.DictWriter(f, cols + ['best_candidate', 'mailing_address']); w.writeheader(); w.writerows(review)
from collections import Counter
print('congregations', len(out), Counter(o['place_method'] for o in out))
print('religious only', Counter(o['place_method'] for o in out if o['religious'] == 'Y'))
