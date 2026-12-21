"""
Regina Public Library branches for the community halo: where they are, when they are open, how many people are in them.

Hours and addresses come from each branch's page on reginalibrary.ca (robots.txt allows /locations; one request every
3 s). People come from the library's own published visit counts (Mill Rate Request 2027-2028, p. "Visits to our physical
locations": 785,073 visits in the first half of 2026, 208,000 of them at Central Library). The library publishes no
staff count by branch, so branches are sized by visits instead: visits per open hour x an assumed 45-minute stay gives
the people inside while open. Central Library uses its own share; the other branches split the rest by their weekly
open hours (an assumption). Weight 1, as public community places.

  CITY=regina python libraries.py <G>          writes <G>/halo/libraries.json
"""
import html, json, os, re, sys, time, urllib.parse, urllib.request

G = sys.argv[1]
UA = {'User-Agent': 'ReginaCommunityEventsCollector/0.1 (non-commercial civic map research)'}
BASE = 'https://www.reginalibrary.ca'
SOURCE = 'https://rplstatic.s3.us-west-2.amazonaws.com/reginalibrary.ca/public/2026-10/RPL%20Mill%20Rate%20Request%202027-2028.pdf'
VISITS_HALF_2026, CENTRAL_HALF_2026, STAY_H = 785073, 208000, 0.75
LOC = 'https://opengis.regina.ca/arcgis/rest/services/Locators/AddressLocator/GeocodeServer/findAddressCandidates'
DAYS = ['Sunday', 'Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday']

def get(u):
    with urllib.request.urlopen(urllib.request.Request(u, headers=UA), timeout=30) as r: return r.read().decode('utf-8', 'replace')
def text(h): return re.sub(r'\s+', ' ', html.unescape(re.sub(r'<[^>]+>', ' ', re.sub(r'<script.*?</script>|<style.*?</style>', '', h, flags=re.S))))
def hrs(s):
    m = re.match(r'(\d+):(\d\d)(am|pm)', s); h = int(m.group(1)) % 12 + (12 if m.group(3) == 'pm' else 0); return h + int(m.group(2)) / 60

idx = get(f'{BASE}/locations'); slugs = sorted(set(re.findall(r'href="/locations/([a-z-]+)"', idx)) - {'holidays'})
branches = []
for sl in slugs:
    time.sleep(3); t = text(get(f'{BASE}/locations/{sl}'))
    m = re.search(r'Weekly hours (.*?) Visit us (.*?) Regina, SK', t)
    if not m: print('no hours on', sl); continue
    week = []
    for d, v in re.findall(r'(Sunday|Monday|Tuesday|Wednesday|Thursday|Friday|Saturday) (Closed|[\d:apm]+ – [\d:apm]+)', m.group(1)):
        if v != 'Closed': a, b = v.split(' – '); week.append([DAYS.index(d), round(hrs(a), 2), round(hrs(b), 2)])
    addr = m.group(2).strip().rstrip(',')
    a0 = addr.upper().replace('.', '').strip(); c = []
    for a in (a0, re.sub(r'^(\d+) (.+) ([NESW])$', r'\1 \3 \2', a0)):          # the City may want "1601 E DEWDNEY AVE"
        q = urllib.parse.urlencode({'Street': a, 'outSR': 4326, 'f': 'json'})
        c = [x for x in json.loads(get(f'{LOC}?{q}')).get('candidates', []) if x.get('score', 0) >= 100]
        if c: break
    branches.append({'slug': sl, 'url': f'{BASE}/locations/{sl}', 'address': addr, 'hours': week, 'weekly_hours': round(sum(b - a for _, a, b in week), 1),
                     'lon': round(c[0]['location']['x'], 6) if c else None, 'lat': round(c[0]['location']['y'], 6) if c else None})
names = {'central-adult': 'Central Library', 'george-bothwell': 'George Bothwell Library', 'glen-elm': 'Glen Elm Library', 'prince-of-wales': 'Prince of Wales Library',
         'regent-place': 'Regent Place Library', 'sherwood-village': 'Sherwood Village Library'}
year_visits, central = VISITS_HALF_2026 * 2, CENTRAL_HALF_2026 * 2
rest_hours = sum(b['weekly_hours'] for b in branches if b['slug'] != 'central-adult')
for b in branches:
    b['name'] = names.get(b['slug'], b['slug'].replace('-', ' ').title() + ' Library')
    v = central if b['slug'] == 'central-adult' else (year_visits - central) * b['weekly_hours'] / rest_hours
    b['visits_year'] = round(v); b['people_open'] = round(v / (b['weekly_hours'] * 52) * STAY_H, 1)
    b['visits_basis'] = 'published (Central Library share)' if b['slug'] == 'central-adult' else 'estimated: remaining visits split by weekly open hours'
os.makedirs(f'{G}/halo', exist_ok=True)
json.dump({'built': time.strftime('%Y-%m-%dT%H:%M:%S'), 'source_hours': f'{BASE}/locations', 'source_visits': SOURCE, 'stay_hours': STAY_H, 'branches': branches},
          open(f'{G}/halo/libraries.json', 'w'), indent=1)
for b in branches: print(f"{b['name']:26s} {b['weekly_hours']:5} h/wk  {b['visits_year']:7d} visits  ~{b['people_open']:5} inside while open  {b['lat']},{b['lon']}")
