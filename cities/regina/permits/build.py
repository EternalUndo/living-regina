"""
City of Regina Building Permit Report (openregina.ca dataset building-permit-report): every permit issued, 2020 to date,
updated by the City every Thursday. Downloads the yearly XLSX files (the current year's file name changes weekly, so it is
looked up in the CKAN catalogue), joins them, places each permit at its address, and writes <OUT>/permits.csv.

Privacy: the report names a contact for each permit. A property owner's name is never kept (the City redacts them from
2026); contractors' names are businesses and are kept. Nothing else about owners is in the report.

Placement: the City's address points, then its parcels, then its live AddressLocator (exact matches only, cached).

  PERMITS_DIR=.../.geo/regina/permits python build.py
"""
import csv, datetime as dt, json, os, re, sys, time, urllib.parse, urllib.request
import openpyxl

OUT = os.environ.get('PERMITS_DIR') or os.path.join(os.path.dirname(os.path.abspath(__file__)), 'out')
RAW = os.path.join(OUT, 'raw'); os.makedirs(RAW, exist_ok=True)
CKAN = 'https://openregina.ca/api/3/action/package_show?id=building-permit-report'
UA = {'User-Agent': 'open-data-client/1.0'}
HOME = os.path.expanduser('~')
LOC_URL = 'https://opengis.regina.ca/arcgis/rest/services/Locators/AddressLocator/GeocodeServer/findAddressCandidates'

def get(url, path=None):
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=60) as r: b = r.read()
    if path: open(path, 'wb').write(b)
    return b

# 1. the yearly files, as the catalogue lists them now
res = json.loads(get(CKAN))['result']['resources']
files = []
for r in res:
    m = re.search(r'(20\d\d)', r.get('name', ''))
    if not m or not r['url'].endswith('.xlsx'): continue
    year = int(m.group(1)); path = os.path.join(RAW, f'permits-{year}.xlsx')
    if year >= dt.date.today().year or not os.path.exists(path): get(r['url'], path); time.sleep(1)   # past years do not change
    files.append((year, path, r['url']))
print('files', [(y, os.path.basename(u)) for y, _, u in sorted(files)])

# 2. one table
COLS = {'Permit Number': 'permit', 'Permit Application Type': 'type', 'Date Issued': 'issued', 'Building Use': 'use', 'Work Class': 'work',
        'Cost of construction:': 'value', 'Estimated Cost of Construction': 'value', 'Number of Units': 'units', 'Number of Stories': 'storeys',
        'Units Lost': 'units_lost', 'Stats Can # of Units Lost': 'units_lost', 'Location': 'location', 'Subdivision Code': 'neighbourhood',
        'Name': 'name', 'Contact Type Description': 'contact_type', 'Construction Type': 'construction_type'}
CI = {k.rstrip(':').strip().lower(): v for k, v in COLS.items()}
rows = []
for year, path, _ in sorted(files):
    ws = openpyxl.load_workbook(path, read_only=True).worksheets[0]
    it = ws.iter_rows(values_only=True); head = [CI.get((h or '').strip().rstrip(':').strip().lower()) for h in next(it)]   # headers vary by year
    for v in it:
        r = {k: x for k, x in zip(head, v) if k}
        if not r.get('permit'): continue
        if (r.get('contact_type') or '').lower().startswith('property owner') or (r.get('name') or '').upper() == 'REDACTED': r['name'] = ''
        d = r.get('issued'); r['issued'] = d.date().isoformat() if isinstance(d, dt.datetime) else str(d or '')[:10]
        r['year'] = year; rows.append(r)
print('permits', len(rows))

# 3. place them
SUF = {'STREET': 'ST', 'AVENUE': 'AVE', 'CRESCENT': 'CRES', 'DRIVE': 'DR', 'ROAD': 'RD', 'BOULEVARD': 'BLVD', 'PLACE': 'PL',
       'COURT': 'CRT', 'TERRACE': 'TERR', 'EAST': 'E', 'WEST': 'W', 'NORTH': 'N', 'SOUTH': 'S'}
def key(a):
    a = re.split(r',\s*REGINA\b', (a or '').upper())[0]
    a = re.sub(r',?\s*UNIT\s*:?\s*\S+', '', a)
    w = [SUF.get(x, x) for x in re.sub(r'[^A-Z0-9 ]', ' ', a).split()]
    if len(w) > 2 and w[-1] in ('E', 'W', 'N', 'S') and w[0].isdigit(): w = [w[0], w[-1]] + w[1:-1]
    return ' '.join(w)
AP = {}
for a in csv.DictReader(open(f'{HOME}/regina-data/property/address-points-with-vacancy.csv', encoding='utf-8-sig')):
    AP.setdefault(key(a['FULLADDRESS']), (float(a['LONGITUDE']), float(a['LATITUDE'])))
PARCEL = {}
for l in open(f'{HOME}/regina-data/boundaries/parcels-2025.geojsonl', encoding='utf-8'):
    f = json.loads(l); a = (f['properties'].get('address') or '').lstrip('#0123456789 ') if (f['properties'].get('address') or '').startswith('#') else f['properties'].get('address')
    if not a: continue
    c = f['geometry']['coordinates'][0][0] if f['geometry']['type'] == 'MultiPolygon' else f['geometry']['coordinates'][0]
    PARCEL.setdefault(key(a), (sum(p[0] for p in c) / len(c), sum(p[1] for p in c) / len(c)))
CACHE = os.path.join(OUT, 'locator_cache.json'); lc = json.load(open(CACHE)) if os.path.exists(CACHE) else {}
def locator(k):
    if k not in lc:
        for kk in [k] + ([re.sub(r'^(\d+) ([NESW]) (.+)$', r'\1 \3 \2', k)] if re.match(r'^\d+ [NESW] ', k) else []):
            q = urllib.parse.urlencode({'Street': kk, 'outSR': 4326, 'f': 'json'})
            try: d = json.loads(get(f'{LOC_URL}?{q}'))
            except Exception: return None
            c = [x for x in d.get('candidates', []) if x.get('score', 0) >= 100]
            lc[k] = [c[0]['location']['x'], c[0]['location']['y']] if c else None
            time.sleep(0.4)
            if lc[k]: break
        if len(lc) % 50 == 0: json.dump(lc, open(CACHE, 'w'))
    return tuple(lc[k]) if lc.get(k) else None
how = {}
for r in rows:
    k = key(r.get('location')); ll, m = AP.get(k), 'address-point'
    if not ll: ll, m = PARCEL.get(k), 'parcel'
    if not ll: ll, m = locator(k), 'city-locator'
    if not ll: m = 'none'
    r['lon'], r['lat'] = (round(ll[0], 6), round(ll[1], 6)) if ll else ('', ''); r['geocode'] = m; how[m] = how.get(m, 0) + 1
json.dump(lc, open(CACHE, 'w'))
print('placed', how)

out = ['permit', 'issued', 'year', 'type', 'use', 'work', 'construction_type', 'value', 'units', 'units_lost', 'storeys', 'location', 'neighbourhood', 'name', 'contact_type', 'lon', 'lat', 'geocode']
with open(os.path.join(OUT, 'permits.csv'), 'w', newline='', encoding='utf-8') as f:
    w = csv.DictWriter(f, out, extrasaction='ignore'); w.writeheader(); w.writerows(sorted(rows, key=lambda r: (r['issued'], r['permit'])))
json.dump({'built': dt.datetime.now().isoformat(timespec='seconds'), 'files': [u for _, _, u in sorted(files)], 'count': len(rows), 'placed': how}, open(os.path.join(OUT, 'meta.json'), 'w'), indent=1)
