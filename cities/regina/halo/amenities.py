"""
Private amenities in Regina for the community halo and as pedestrian destinations: bars, pubs, restaurants, cafes, fast
food, nightclubs, cinemas, gyms, salons, grocery and other shops, malls, plus a few other private draws (casino, theatres,
bowling, banks, fuel stations, farmers' market). Each one gets a weekly opening-hours table and an estimated number of
people inside while it is open.

Sources (read only)
  /home/ubuntu/regina-data/places/osm-businesses-amenities.json   Overpass dump of the Regina box (base 2026-12-14)
  <G>/osm/region.osm.pbf                                          OSM extract: adds anything the dump lacks, and gives
                                                                  mall polygons (to flag shops inside a mall)
  No City business-licence list is published (openregina.ca has none: `regina-data search "business licence"` and
  "licence"/"license"/"liquor" return only job descriptions and an FOI on taxi licences), so OSM is the only list of
  individual businesses. StatCan Canadian Business Counts (table 33-10-1176-01, June 2026) are used only to estimate how
  much OSM is missing; no business is ever added from them.

Licence: (c) OpenStreetMap contributors, ODbL 1.0. Anything built from amenities.json must show
  "(c) OpenStreetMap contributors" and stay under ODbL (share-alike for the derived database).

Hours ([[day, start_h, end_h], ...], day 0 = Sunday .. 6 = Saturday, hours as decimals)
  * opening_hours tags are evaluated with opening-hours-py (the Rust `opening-hours` evaluator, maintained) over a
    reference week with no holidays: Sun 2027-03-07 to Sat 2027-03-13. A summer week (Sun 2027-07-11 to Sat 07-17) is
    also evaluated; `hours_summer` is written only when it differs (seasonal rules such as "Oct-May off").
  * Past midnight: a span that runs past 00:00 stays on the day it opened and ends after 24 (Fri 20:00-02:00 is
    [5, 20, 26]); Saturday's late spans wrap to Sunday morning. 24/7 is [d, 0, 24] for every day.
  * "unknown" parts (comments such as "by appointment") count as closed. A tag that never yields an open hour in either
    week, or that cannot be parsed even after light clean-up, falls back to estimated hours (hours_issue says why).
  * No tag: hours_basis 'estimated'. Typical hours for a kind/category are the per-day median of the tagged Regina peers
    when at least MIN_PEERS have hours (a day counts as open when at least half the peers open that day); otherwise the
    hand table HAND_HOURS below (Regina-typical hours, chosen by hand, not measured). The table used is in meta.

People present when open (people_present_when_open, always an estimate)
  Average number of people inside (customers + staff) across the open hours, not the peak. Per kind/category from the
  PEOPLE table below (rules of thumb, not measured). With a numeric capacity/seats tag: seats x OCCUPANCY[category] +
  staff. Malls: footprint area / 100 m2 per person (clamped 60-1500), raised to 1.2 x the sum of the mapped amenities inside
  it when that is larger. It is the whole mall: amenities whose point is inside a mall polygon carry in_mall and must not
  be added on top of the mall's figure.

  CITY=regina python amenities.py <G>        writes <G>/halo/amenities.json
"""
import collections, datetime as dt, json, math, os, re, statistics, sys

import opening_hours as ohlib
import osmium
from osmium.filter import KeyFilter
from shapely.geometry import Point, Polygon, MultiPolygon
from shapely.prepared import prep

G = sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(__file__), '../../../.geo/regina')
DUMP = '/home/ubuntu/regina-data/places/osm-businesses-amenities.json'
PBF = f'{G}/osm/region.osm.pbf'
OUT = f'{G}/halo/amenities.json'
S, N, W, E = 50.3373, 50.5531, -104.7882, -104.4496
REF_WEEK = dt.datetime(2027, 3, 7)        # a Sunday, no Canadian or Saskatchewan holiday that week
SUMMER_WEEK = dt.datetime(2027, 7, 11)    # a Sunday, between Canada Day and Saskatchewan Day
MIN_PEERS = 10
DAYS = ['Su', 'Mo', 'Tu', 'We', 'Th', 'Fr', 'Sa']

# ---------------------------------------------------------------- classification
BAR = {'bar', 'biergarten', 'hookah_lounge', 'karaoke_box'}
SALON = {'hairdresser', 'beauty', 'nails', 'massage', 'tattoo', 'piercing', 'barber', 'cosmetics_salon'}
GROCERY = {'supermarket', 'convenience', 'greengrocer', 'butcher', 'deli', 'health_food', 'seafood', 'cheese', 'food',
           'frozen_food', 'grocery', 'bakery', 'wholesale', 'dairy', 'farm', 'spices', 'pastry'}
NOT_A_SHOP = {'vacant', 'no', 'disused', 'closed', 'empty'}
OTHER_AMENITY = {'casino', 'gambling', 'theatre', 'bank', 'bureau_de_change', 'money_transfer', 'fuel', 'marketplace',
                 'events_venue', 'conference_centre', 'arts_centre'}
OTHER_LEISURE = {'bowling_alley', 'amusement_arcade', 'escape_game', 'trampoline_park', 'indoor_play', 'dance',
                 'miniature_golf', 'adult_gaming_centre', 'hackerspace'}
PUBLIC_SPORTS = re.compile(r'leisure cent|sportplex|field ?house|arena|aquatic|pool|athletics complex|tennis courts|rink', re.I)
PRIVATE_FITNESS = re.compile(r'ymca|ywca|climb|fitness|gym|yoga|crossfit|boxing|martial|pilates|dojo|strength|barre', re.I)
NOT_PUBLIC_FITNESS = re.compile(r'^pool$|police', re.I)    # rooms inside institutional buildings, not open to the public


def classify(t):
    """(category, kind) or None. Public facilities (City rec centres, libraries, schools) are left to other layers."""
    a, s, l = t.get('amenity'), t.get('shop'), t.get('leisure')
    if a in BAR: return 'bar', a
    if a == 'pub': return 'pub', a
    if a in ('restaurant', 'food_court'): return 'restaurant', a
    if a in ('cafe', 'ice_cream', 'internet_cafe'): return 'cafe', a
    if a == 'fast_food': return 'fast_food', a
    if a in ('nightclub', 'stripclub'): return 'nightclub', a
    if a == 'cinema': return 'cinema', a
    if a == 'pharmacy': return 'shop', 'pharmacy'
    if a in OTHER_AMENITY: return 'other', a
    if l == 'fitness_centre':
        return None if NOT_PUBLIC_FITNESS.search(t.get('name', '')) else ('fitness', 'fitness_centre')
    if l == 'sports_centre':
        nm, op = t.get('name', ''), t.get('operator', '')
        if not nm or PUBLIC_SPORTS.search(nm) or re.search(r'city of regina|university|school', op, re.I): return None
        if PRIVATE_FITNESS.search(nm) or t.get('sport') in ('climbing', 'yoga', 'fitness', 'martial_arts'): return 'fitness', 'sports_centre'
        return 'other', f"club_{t.get('sport', 'sport').split(';')[0]}"    # private curling / tennis clubs
    if l in OTHER_LEISURE: return 'other', l
    if s:
        if s in NOT_A_SHOP: return None
        if s == 'mall': return 'mall', 'mall'
        if s in SALON: return 'salon', s
        if s in GROCERY: return 'grocery', s
        return 'shop', s
    return None


def closed_for_good(t):
    return any(k.split(':')[0] in ('disused', 'abandoned', 'was', 'demolished', 'razed') for k in t if ':' in k and k.split(':')[1] in ('shop', 'amenity', 'leisure')) \
        or t.get('end_date', '9999') < dt.date.today().isoformat() or re.search(r'\((permanently )?closed\)', t.get('name', ''), re.I)

# ---------------------------------------------------------------- hours
def _norm(h):
    """Light clean-up for tags opening-hours-py rejects (e.g. 'Mo-Sa 10:00-17:00,Su Closed')."""
    h = re.sub(r'\bclosed\b', 'off', h, flags=re.I)
    h = re.sub(r',\s*(?=(Mo|Tu|We|Th|Fr|Sa|Su|PH)\b)', '; ', h)
    h = re.sub(r'\b(\d):(\d\d)', r'0\1:\2', h)
    return h


D2 = r'(?:Mo|Tu|We|Th|Fr|Sa|Su|PH)'


def _pre(h):
    """'Mo-Th, Su 11:00-23:00' is, to the spec, a 24-hour Mo-Th rule plus a Sunday rule; mappers mean 'Mo-Th,Su'."""
    return re.sub(rf'(\b{D2}(?:-{D2})?),\s+(?={D2}\b)', r'\1,', h)


def parse_oh(raw):
    pre = _pre(raw)
    for h in (pre, _norm(pre)):
        try: return ohlib.OpeningHours(h, country='CA'), (h != raw)
        except Exception: pass
    return None, None


def rules(raw):
    """[(days set, [(start_h, end_h), ...])] from the plain 'days times' rules of a tag (for the midnight-spill fix)."""
    out = []
    for r in re.split(r';|,\s+(?=' + D2 + r'\b)', _pre(raw)):
        r = r.strip()
        m = re.match(rf'^((?:{D2}(?:-{D2})?)(?:,(?:{D2}(?:-{D2})?))*)?\s*(.*)$', r)
        sel, rest = m.group(1), m.group(2)
        days = set()
        for part in (sel or 'Su-Sa').split(','):
            if part == 'PH': continue
            d0, d1 = (part.split('-') + [part])[:2]
            i, j = DAYS.index(d0), DAYS.index(d1)
            days |= {k for k in range(7) if (i <= j and i <= k <= j) or (i > j and (k >= i or k <= j))}
        tr = [(int(a) + int(b) / 60, int(c) + int(e) / 60) for a, b, c, e in re.findall(r'(\d\d?):(\d\d)\s*-\s*(\d\d?):(\d\d)', rest)]
        if tr: out.append((days, tr))
    return out


def restore_spill(raw, spans):
    """opening-hours-py lets a later rule for the next day cut off the after-midnight part of 'Fr 11:00-02:00' (the strict
    reading of the spec). Mappers mean 'closes at 2 a.m.', so a span ending at exactly 24 whose own rule says it runs to
    e.g. 02:00 is extended to 26, unless the next day already opens before then."""
    rs, fixed = rules(raw), False
    for sp in spans:
        d, s0, s1 = sp
        if s1 != 24: continue
        ends = [e for days, tr in rs if d in days for a, e in tr if abs(a - s0) < 1e-6 and 0 < e < a]
        if not ends: continue
        nxt = [a for dd, a, _ in spans if dd == (d + 1) % 7]
        if nxt and min(nxt) < ends[0]: continue
        sp[2] = round(24 + ends[0], 2); fixed = True
    return fixed


def week_spans(o, sunday):
    """Open spans of one week as [[day, start_h, end_h]], spans past midnight kept on their opening day."""
    t0, t1 = sunday - dt.timedelta(days=1), sunday + dt.timedelta(days=8)
    runs = []
    for a, b, st, _ in o.intervals(t0, t1):
        if str(st).lower().endswith('open'):
            a, b = max(a, t0), min(b, t1)
            if runs and runs[-1][1] == a: runs[-1][1] = b
            else: runs.append([a, b])
    out = []
    for a, b in runs:
        pieces, x = [], a
        while x < b:
            mid = dt.datetime.combine(x.date() + dt.timedelta(days=1), dt.time())
            pieces.append([x, min(b, mid)]); x = mid
        merged = []
        for p in pieces:
            # a short tail after midnight belongs to the evening before (not when the evening span is itself a full day)
            if merged and p[0].time() == dt.time() and merged[-1][0].time() != dt.time() and p[1].time() != dt.time() and p[1].hour <= 12:
                merged[-1][1] = p[1]
            else: merged.append(p)
        for s0, s1 in merged:
            if not (sunday <= s0 < sunday + dt.timedelta(days=7)): continue
            day = (s0.date() - sunday.date()).days
            h0 = s0.hour + s0.minute / 60
            h1 = (s1 - dt.datetime.combine(s0.date(), dt.time())).total_seconds() / 3600
            out.append([day, round(h0, 2), round(h1, 2)])
    return sorted(out)


def weekly_h(sp): return round(sum(b - a for _, a, b in sp), 1)


HAND_HOURS = {   # (days, start, end) rows; Regina-typical, chosen by hand. Used only where < MIN_PEERS tagged peers exist.
    'restaurant': [('Su-Th', 11, 21), ('Fr-Sa', 11, 22)],
    'fast_food': [('Su-Sa', 10, 23)],
    'cafe': [('Mo-Fr', 7, 18), ('Sa-Su', 8, 17)],
    'bar': [('Mo-Sa', 15, 26), ('Su', 15, 24)],          # Saskatchewan licensed premises may serve until 2 a.m.
    'pub': [('Su-Th', 11, 24), ('Fr-Sa', 11, 26)],
    'nightclub': [('Th-Sa', 21, 26)],
    'cinema': [('Mo-Fr', 15, 23), ('Sa-Su', 11, 23)],
    'fitness': [('Mo-Fr', 5, 22), ('Sa-Su', 7, 20)],
    'salon': [('Tu-Fr', 9, 18), ('Sa', 9, 16)],
    'grocery': [('Mo-Sa', 8, 22), ('Su', 9, 21)],
    'shop': [('Mo-Sa', 10, 18), ('Su', 12, 17)],
    'mall': [('Mo-Fr', 10, 21), ('Sa', 10, 18), ('Su', 11, 17)],
    'other': [('Mo-Fr', 9, 17)],
    # kinds
    'convenience': [('Su-Sa', 7, 23)], 'supermarket': [('Mo-Sa', 8, 22), ('Su', 9, 21)],
    'wholesale': [('Mo-Fr', 10, 20.5), ('Sa', 9.5, 18), ('Su', 10, 18)], 'bakery': [('Tu-Sa', 7, 17)],
    'department_store': [('Mo-Sa', 8, 22), ('Su', 9, 21)], 'doityourself': [('Mo-Fr', 7, 21), ('Sa', 8, 20), ('Su', 9, 18)],
    'hardware': [('Mo-Fr', 8, 18), ('Sa', 9, 17)], 'pharmacy': [('Mo-Fr', 9, 21), ('Sa', 9, 18), ('Su', 10, 18)],
    'alcohol': [('Mo-Sa', 10, 22), ('Su', 11, 20)], 'cannabis': [('Su-Sa', 10, 22)],
    'bank': [('Mo-Fr', 9.5, 17)], 'fuel': [('Su-Sa', 6, 23)], 'casino': [('Su-Sa', 9, 27)],
    'theatre': [('We-Sa', 19, 22.5)], 'marketplace': [('Sa', 9, 14)], 'events_venue': [('Fr-Sa', 18, 24)],
    'bowling_alley': [('Mo-Th', 12, 22), ('Fr-Sa', 12, 24), ('Su', 12, 20)], 'amusement_arcade': [('Su-Sa', 11, 22)],
    'escape_game': [('Mo-Fr', 16, 22), ('Sa-Su', 11, 22)], 'gambling': [('Su-Sa', 10, 23)],
    'club_curling': [('Mo-Fr', 17, 23), ('Sa-Su', 9, 18)], 'club_tennis': [('Su-Sa', 8, 21)],
    'ice_cream': [('Su-Sa', 12, 22)], 'car_repair': [('Mo-Fr', 8, 17.5)], 'car': [('Mo-Fr', 9, 20), ('Sa', 9, 17)],
    'storage_rental': [('Mo-Fr', 9, 17), ('Sa', 9, 16)], 'tyres': [('Mo-Fr', 8, 17.5), ('Sa', 8, 16)],
}
def expand(rows):
    out = []
    for days, a, b in rows:
        d0, d1 = (days.split('-') + [days])[:2]
        i, j = DAYS.index(d0), DAYS.index(d1)
        for k in range(7):
            if (i <= j and i <= k <= j) or (i > j and (k >= i or k <= j)): out.append([k, a, b])
    return sorted(out)


def peer_median(weeks):
    """Per day: open if >= half the peers open that day; start/end = median of first start / last end."""
    out = []
    for d in range(7):
        day = [[s for s in w if s[0] == d] for w in weeks]
        day = [x for x in day if x]
        if len(day) * 2 < len(weeks): continue
        out.append([d, round(statistics.median(min(s[1] for s in x) for x in day) * 2) / 2,
                    round(statistics.median(max(s[2] for s in x) for x in day) * 2) / 2])
    return out

# ---------------------------------------------------------------- people
PEOPLE = {  # avg people inside while open = customers + staff (rules of thumb, not measured)
    'restaurant': (18, 7, 'full-service room of ~70 seats, ~25 % full averaged over the open day, plus kitchen/floor staff'),
    'fast_food': (6, 6, 'counter + a few tables; most trade is take-out / drive-through'),
    'cafe': (7, 3, '~30 seats, low turnover'),
    'bar': (20, 5, 'evening-weighted; quiet afternoons, fuller late'),
    'pub': (24, 6, 'larger rooms with food, steadier through the day'),
    'nightclub': (80, 10, 'average over open hours; peaks several times higher near midnight'),
    'cinema': (100, 10, 'Regina multiplexes (8-12 screens, ~1,500-2,500 seats) at ~5 % average seat occupancy over the open hours'),
    'fitness': (17, 3, 'chain gym / studio average; studios lower, big-box gyms higher'),
    'salon': (3, 2, '2-4 chairs, appointments'),
    'grocery': (10, 4, 'small food store'),
    'shop': (4, 2, 'small store'),
    'other': (10, 3, 'generic'),
    # kinds
    'supermarket': (60, 20, 'full-size supermarket (Superstore, Sobeys, Safeway, Co-op)'),
    'convenience': (2, 2, ''), 'wholesale': (200, 50, 'Costco-scale warehouse club'),
    'greengrocer': (5, 2, ''), 'butcher': (4, 3, ''), 'bakery': (5, 3, ''), 'deli': (5, 3, ''),
    'department_store': (60, 20, 'Walmart / Canadian Tire / Winners scale'), 'doityourself': (40, 15, 'Home Depot / Rona scale'),
    'hardware': (8, 4, ''), 'furniture': (6, 4, ''), 'car': (6, 8, 'dealership'), 'car_repair': (3, 4, ''), 'tyres': (3, 4, ''),
    'garden_centre': (15, 5, ''), 'electronics': (8, 4, ''), 'clothes': (6, 3, ''), 'pharmacy': (10, 5, 'pharmacy with front store'),
    'storage_rental': (1, 1, ''), 'variety_store': (8, 3, 'dollar store'), 'sports': (6, 3, ''), 'alcohol': (5, 2, ''),
    'cannabis': (2, 2, ''), 'mobile_phone': (2, 2, ''),
    'casino': (450, 100, 'Casino Regina: ~800 slots and ~40 tables at roughly half use averaged over the day'),
    'gambling': (40, 5, 'bingo hall'), 'theatre': (150, 20, 'estimated hours are performance windows; capacity tag used when present'),
    'bank': (6, 8, 'branch'), 'fuel': (2, 2, 'pumps plus kiosk'), 'marketplace': (300, 50, 'outdoor farmers\' market while running'),
    'events_venue': (60, 8, ''), 'bowling_alley': (25, 4, ''), 'amusement_arcade': (15, 3, ''), 'escape_game': (6, 2, ''),
    'club_curling': (30, 3, 'league nights'), 'club_tennis': (10, 1, ''), 'ice_cream': (6, 3, ''),
}
OCCUPANCY = {'restaurant': 0.25, 'fast_food': 0.2, 'cafe': 0.25, 'bar': 0.35, 'pub': 0.35, 'nightclub': 0.3, 'cinema': 0.05,
             'other': 0.4, 'fitness': 0.2, 'mall': 0.3, 'shop': 0.3, 'grocery': 0.3, 'salon': 0.5}
MALL_M2_PER_PERSON, MALL_MIN, MALL_MAX = 100, 60, 1500


def num(v):
    m = re.match(r'^\s*(\d+(?:\.\d+)?)\s*$', str(v or ''))
    return float(m.group(1)) if m else None


def people(cat, kind, cap, area_m2):
    if cat == 'mall':
        if area_m2: return int(min(MALL_MAX, max(MALL_MIN, area_m2 / MALL_M2_PER_PERSON))), f'mall footprint {int(area_m2)} m2 / {MALL_M2_PER_PERSON} m2 per person'
        return 200, 'mall with no polygon: default 200'
    cu, st, why = PEOPLE.get(kind) or PEOPLE[cat]
    if cap:
        return int(round(cap['value'] * OCCUPANCY.get(cat, 0.3) + st)), f"{cap['tag']}={cap['value']:g} x {OCCUPANCY.get(cat, 0.3)} occupancy + {st} staff"
    return cu + st, f"{'kind ' + kind if kind in PEOPLE else 'category ' + cat}: {cu} customers + {st} staff" + (f' ({why})' if why else '')

# ---------------------------------------------------------------- geometry
def area_m2(poly):
    lat0 = math.radians(poly.centroid.y); kx, ky = 111320 * math.cos(lat0), 110540
    from shapely.affinity import scale
    return scale(poly, kx, ky, origin=(0, 0)).area


def inside(lat, lon): return S <= lat <= N and W <= lon <= E

# ---------------------------------------------------------------- load
def load():
    dump = json.load(open(DUMP))
    feats = {}
    for e in dump['elements']:
        t = e.get('tags', {})
        lat, lon = (e['lat'], e['lon']) if 'lat' in e else (e.get('center', {}).get('lat'), e.get('center', {}).get('lon'))
        if lat is None: continue
        feats[(e['type'][0], e['id'])] = dict(tags=t, lat=lat, lon=lon, source='overpass')
    polys, added = {}, collections.Counter()
    fp = (osmium.FileProcessor(PBF).with_locations().with_areas(KeyFilter('shop', 'amenity', 'leisure'))
          .with_filter(KeyFilter('shop', 'amenity', 'leisure')))
    for o in fp:
        t = dict(o.tags)
        if o.is_area():
            key = ('w' if o.from_way() else 'r', o.orig_id())
            try:
                ps = [Polygon([(n.lon, n.lat) for n in ring], [[(n.lon, n.lat) for n in inner] for inner in o.inner_rings(ring)]) for ring in o.outer_rings()]
            except Exception: continue
            if not ps: continue
            g = MultiPolygon(ps) if len(ps) > 1 else ps[0]
            if not g.is_valid: g = g.buffer(0)
            c = g.representative_point()
            if not inside(c.y, c.x): continue
            polys[key] = g
            if key not in feats and classify(t):
                feats[key] = dict(tags=t, lat=c.y, lon=c.x, source='pbf'); added[key[0]] += 1
        elif o.is_node():
            if not o.location.valid() or not inside(o.location.lat, o.location.lon): continue
            key = ('n', o.id)
            if key not in feats and classify(t):
                feats[key] = dict(tags=t, lat=o.location.lat, lon=o.location.lon, source='pbf'); added['n'] += 1
    return dump, feats, polys, added


def norm_name(s):
    s = re.sub(r"['’`]s\b", '', (s or '').lower())
    return re.sub(r'[^a-z0-9]+', ' ', s).strip()


def main():
    dump, feats, polys, added = load()
    items, skipped = [], collections.Counter()
    for (typ, oid), f in feats.items():
        t = f['tags']; c = classify(t)
        if not c: continue
        if closed_for_good(t): skipped['closed/disused'] += 1; continue
        cat, kind = c
        name = t.get('name') or t.get('brand')
        if not name and kind in ('yes', 'fuel', 'bank', 'events_venue'): skipped['unnamed generic'] += 1; continue
        items.append(dict(typ=typ, oid=oid, tags=t, cat=cat, kind=kind, name=name, lat=f['lat'], lon=f['lon'], source=f['source']))

    # dedupe: same normalized name and category within 80 m (node + building outline, repeated market nodes ...)
    def score(x): return ('opening_hours' in x['tags'], len(x['tags']), x['typ'] != 'n')
    items.sort(key=score, reverse=True)
    kept, dup = [], 0
    for x in items:
        nn = norm_name(x['name'])
        twin = None
        if nn:
            for k in kept:
                if k['cat'] == x['cat'] and norm_name(k['name']) == nn and \
                        math.hypot((k['lat'] - x['lat']) * 110540, (k['lon'] - x['lon']) * 71000) < 80:
                    twin = k; break
        if twin: twin.setdefault('merged', []).append(f"osm:{x['typ']}{x['oid']}"); dup += 1
        else: kept.append(x)

    # hours
    for x in kept:
        raw = x['tags'].get('opening_hours')
        x['raw'] = raw; x['issue'] = None; x['spans'] = None
        if not raw: continue
        o, cleaned = parse_oh(raw)
        if o is None: x['issue'] = 'unparseable'; continue
        try:
            sp, su = week_spans(o, REF_WEEK), week_spans(o, SUMMER_WEEK)
        except Exception as e:
            x['issue'] = f'evaluation error: {e}'; continue
        if not sp and not su: x['issue'] = 'no open hours in reference or summer week (comment-only or "by appointment")'; continue
        fx = restore_spill(raw, sp) | restore_spill(raw, su)
        x['spans'], x['summer'] = sp, (su if su != sp else None)
        notes = (['parsed after clean-up'] if cleaned else []) + (['after-midnight closing restored'] if fx else [])
        if x['cat'] in ('shop', 'salon', 'grocery', 'mall', 'fitness', 'cinema') and x['kind'] not in ('convenience', 'alcohol', 'fuel') \
                and any(e > 27 for _, _, e in sp) and len(sp) < 7:
            notes.append('suspicious: shop open past 03:00 (likely a tagging slip), kept as tagged')
        x['issue'] = '; '.join(notes) or None

    # typical hours: kind peers, then category peers, then hand table
    by = collections.defaultdict(list)
    for x in kept:
        if x['spans']:
            by[('kind', x['kind'])].append(x['spans']); by[('cat', x['cat'])].append(x['spans'])
    typical, typical_used = {}, {}

    def typical_for(cat, kind):
        for key, label in ((('kind', kind), kind), (('cat', cat), cat)):
            if key[0] == 'kind' and kind == cat: continue
            peers = by.get(key, [])
            if len(peers) >= MIN_PEERS:
                return label, peer_median(peers), f'median of {len(peers)} tagged Regina {label} peers'
            if label in HAND_HOURS: return label, expand(HAND_HOURS[label]), f'hand table ({len(peers)} tagged peers < {MIN_PEERS})'
        return cat, expand(HAND_HOURS[cat]), 'hand table'

    # mall polygons for in_mall
    mall_polys = [(f"osm:{k[0]}{k[1]}", prep(g), g) for k, g in polys.items() if feats.get(k, {}).get('tags', {}).get('shop') == 'mall']
    out = []
    for x in kept:
        t = x['tags']; cat, kind = x['cat'], x['kind']; xid = f"osm:{x['typ']}{x['oid']}"
        if x['spans'] is not None:
            hours, basis, summer = x['spans'], 'osm', x.get('summer')
        else:
            label, hours, why = typical_for(cat, kind)
            typical_used[label] = dict(hours=hours, basis=why, weekly_h=weekly_h(hours))
            basis, summer = 'estimated', None
        cap = None
        for tag in ('capacity', 'seats', 'capacity:persons', 'capacity:seats'):
            v = num(t.get(tag))
            if v and v > 0: cap = dict(tag=tag, value=v); break
        g = polys.get((x['typ'], x['oid']))
        a = area_m2(g) if g is not None else None
        ppl, pbasis = people(cat, kind, cap, a)
        pt = Point(x['lon'], x['lat'])
        in_mall = next((mid for mid, pg, _ in mall_polys if mid != xid and pg.contains(pt)), None) if cat != 'mall' else None
        addr = ' '.join(v for v in (t.get('addr:housenumber'), t.get('addr:street')) if v) or None
        rec = dict(id=xid, name=x['name'], category=cat, kind=kind, lon=round(x['lon'], 6), lat=round(x['lat'], 6),
                   opening_hours=x['raw'], hours=hours, hours_basis=basis, weekly_open_h=weekly_h(hours))
        if summer: rec['hours_summer'] = summer
        if x['issue']: rec['hours_issue'] = x['issue']
        rec.update(capacity_hint=cap, footprint_m2=round(a) if a and cat in ('mall', 'cinema', 'other', 'shop', 'grocery', 'fitness') else None,
                   people_present_when_open=ppl, people_basis=pbasis, people_estimated=True, in_mall=in_mall,
                   brand=t.get('brand'), address=addr, source=x['source'])
        if x.get('merged'): rec['merged_ids'] = x['merged']
        if not t.get('name'): rec['unnamed'] = True
        out.append(rec)
    # a mall's figure covers everyone inside it: at least the mapped amenities inside it plus 20 % for corridors and food court
    inner = collections.defaultdict(int)
    for r in out:
        if r['in_mall']: inner[r['in_mall']] += r['people_present_when_open']
    for r in out:
        if r['category'] == 'mall' and inner[r['id']] * 1.2 > r['people_present_when_open']:
            r['people_present_when_open'] = int(round(inner[r['id']] * 1.2))
            r['people_basis'] += f"; raised to 1.2 x the {inner[r['id']]} people estimated for the mapped amenities inside it"
    out.sort(key=lambda r: (r['category'], r['name'] or '', r['id']))

    cnt = collections.Counter(r['category'] for r in out)
    real = collections.Counter(r['category'] for r in out if r['hours_basis'] == 'osm')
    by_cat = {c: dict(count=cnt[c], with_osm_hours=real[c], pct_osm_hours=round(100 * real[c] / cnt[c], 1)) for c in sorted(cnt)}
    kinds = collections.Counter((r['category'], r['kind']) for r in out)
    meta = dict(
        generated=dt.datetime.now().astimezone().isoformat(timespec='seconds'),
        licence='Open Database License (ODbL) 1.0', attribution='(c) OpenStreetMap contributors',
        attribution_note='Show "(c) OpenStreetMap contributors" wherever this layer is displayed; databases derived from it stay ODbL (share-alike).',
        sources=dict(overpass_dump=DUMP, overpass_base=dump.get('osm3s', {}).get('timestamp_osm_base'), pbf=os.path.abspath(PBF),
                     added_from_pbf=dict(added), business_licences='none published by the City of Regina (openregina.ca searched 2026-12-21)'),
        bounds=dict(lat=[S, N], lon=[W, E]), reference_week=REF_WEEK.date().isoformat(), summer_week=SUMMER_WEEK.date().isoformat(),
        hours_format='[[day 0=Sun..6=Sat, start_h, end_h]]; end_h > 24 runs past midnight into the next day (Sat wraps to Sun)',
        count=len(out), duplicates_merged=dup, skipped=dict(skipped), by_category=by_cat,
        pct_with_osm_hours=round(100 * sum(real.values()) / len(out), 1),
        kinds={f'{c}/{k}': n for (c, k), n in sorted(kinds.items(), key=lambda kv: -kv[1])},
        typical_hours_used=typical_used,
        hand_hours_table={k: expand(v) for k, v in HAND_HOURS.items()},
        people_table={k: dict(customers=v[0], staff=v[1], note=v[2]) for k, v in PEOPLE.items()},
        people_rules=dict(meaning='average people inside (customers + staff) across open hours, not peak; all estimated',
                          capacity_tag='capacity/seats x OCCUPANCY[category] + staff', occupancy=OCCUPANCY,
                          mall=f'footprint m2 / {MALL_M2_PER_PERSON}, clamped {MALL_MIN}-{MALL_MAX}; counts the whole mall, so amenities with in_mall are already inside that figure'),
        coverage=coverage(cnt, kinds),
    )
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, 'w') as fh: json.dump(dict(meta=meta, amenities=out), fh, indent=1, ensure_ascii=False)
    print(f'{len(out)} amenities -> {OUT}; {meta["pct_with_osm_hours"]} % with OSM hours; {dup} duplicates merged; added from pbf {dict(added)}')
    for c, v in by_cat.items(): print(f'  {c:11s} {v["count"]:5d}  osm hours {v["pct_osm_hours"]:5.1f} %')


# StatCan Canadian Business Counts, with employees, June 2026 (table 33-10-1176-01), City of Regina CSD (member 407),
# all employment sizes. Business locations WITH employees only: sole proprietors (many salons, small shops) are not in it.
CBC = {'source': 'Statistics Canada, Table 33-10-1176-01 Canadian Business Counts, with employees, CMAs and CSDs, June 2026; Regina (CY) CSD',
       '722 food services and drinking places': 609, '7225 restaurants (full, limited-service, cafes)': 572, '7224 drinking places': 12,
       '4451 grocery retailers': 85, '4452 specialty food retailers': 32, '8121 personal care services': 163,
       '7139 other amusement and recreation (fitness, golf, bowling ...)': 61, '44-45 retail trade (all)': 919, '4571 gasoline stations': 61}


def coverage(cnt, kinds):
    k = lambda cat, kind: kinds.get((cat, kind), 0)
    eat = cnt['restaurant'] + cnt['fast_food'] + cnt['cafe']; drink = cnt['bar'] + cnt['pub'] + cnt['nightclub']
    groc = sum(n for (c, kd), n in kinds.items() if c == 'grocery' and kd not in ('wholesale',))
    retail = cnt['shop'] + cnt['grocery'] + k('other', 'fuel')
    rows = [
        ('food services and drinking places', eat + drink, CBC['722 food services and drinking places']),
        ('restaurants + fast food + cafes', eat, CBC['7225 restaurants (full, limited-service, cafes)']),
        ('grocery (supermarket, convenience, specialty food)', groc, CBC['4451 grocery retailers'] + CBC['4452 specialty food retailers']),
        ('salons (hair, beauty, nails, massage, tattoo)', cnt['salon'], CBC['8121 personal care services']),
        ('retail incl. grocery, pharmacy, fuel', retail, CBC['44-45 retail trade (all)']),
    ]
    return dict(benchmark=CBC['source'], rows=[dict(what=w, osm=o, statcan_employer_locations=s, osm_share_pct=round(100 * o / s)) for w, o, s in rows],
                caveats=['StatCan counts employer business locations only; non-employer businesses (sole proprietors) add more storefronts, so true coverage is lower than these shares',
                         'StatCan also counts locations with no walk-in floor (caterers, food trucks, online retail, head offices), which pushes the other way',
                         'drinking places (NAICS 7224) = 12 is not comparable: most Regina bars and pubs are licensed as restaurants, and fall under 7225',
                         'OSM in Regina is uneven: downtown, Cathedral and big-box power centres are well mapped; suburban strip malls and inside malls are thin'])


if __name__ == '__main__':
    main()
