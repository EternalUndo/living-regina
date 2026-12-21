"""
Where each religious congregation in the CRA list actually gathers.

CRA gives mailing addresses (sometimes a treasurer's house or a PO box). The building comes from OpenStreetMap: places of
worship (amenity=place_of_worship) and named church buildings, matched to the charity by name. Order of trust:
  osm-poi / osm-building   name match to a mapped place of worship (score >= 0.75, the mailing address within 300 m adding 0.2), never across traditions
  mailing                  the charity's geocoded street address, when the tax roll says it is not a home (place_name holds its class)
  mailing-unverified       the address is not in the tax roll (often exempt church land): mapped, flagged for checking
  none-home-address        the mailing address is a home (Residential/Condominium/Multi-Residential): never mapped
  none                     PO box or no address: left off the map, listed for hand placement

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
def addr_key(a):
    w = re.sub(r'[^A-Z0-9 ]', ' ', (a or '').upper()).split()
    return ' '.join(SUF.get(x, x) for x in w)
KIND = {}
for t in csv.DictReader(open(os.path.expanduser('~/regina-data/property/tax-roll-2026.csv'), encoding='utf-8')):
    KIND.setdefault(addr_key(t['address'] or t['input_address']), t['property_class'] or '')
def home(a):
    k = KIND.get(addr_key(a))
    return k is not None and bool(re.match(r'(Residential|Condominium|Multi-Residential) \(100', k)), k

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
    lon, lat = (inv(x, n) if x is not None else (None, None))
    rec = {'bn': r['bn'], 'name': r['operating_name'] or r['legal_name'], 'religious': 'Y' if religious else 'N',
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
