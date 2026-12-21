#!/usr/bin/env python3
"""Collect PUBLIC community events in Regina, SK into events.jsonl (+ rinks.geojson, summary).

Run:  .venv/bin/python collect.py [--days 60] [--no-html] [--offline]
  --no-html   skip the three City of Regina HTML-parsed sources (rinks page, indoor public
              skates, leisure-centre 7-day schedules) and use only machine-readable feeds
  --offline   re-parse the cached raw/ responses without touching the network

Politeness: one honest User-Agent, robots.txt checked for every URL, >= 2.5 s between
requests to the same host (more if the site sets Crawl-delay), no retries, no bypassing.
Memory: everything is small (largest input is the 9 MB City address-points CSV, read once).
"""
import argparse, base64, csv, datetime as dt, hashlib, html, json, os, re, sys, time
import urllib.robotparser
from collections import Counter, defaultdict
from urllib.parse import urlparse, urljoin
from zoneinfo import ZoneInfo

import requests
import icalendar
import recurring_ical_events

# where the output goes: EVENTS_DIR (the nightly run uses .geo/regina/events), else beside this script
HERE = os.environ.get("EVENTS_DIR") or os.path.dirname(os.path.abspath(__file__))
RAW = os.path.join(HERE, "raw")
REF = os.path.join(HERE, "ref")
ADDRESS_POINTS = "/home/ubuntu/regina-data/property/address-points-with-vacancy.csv"  # read-only
TZ = ZoneInfo("America/Regina")
UA = "ReginaCommunityEventsCollector/0.1 (non-commercial civic map research)"
MIN_DELAY = 2.5

# ----------------------------------------------------------------------------- HTTP
class Polite:
    def __init__(self, offline=False):
        self.s = requests.Session(); self.s.headers["User-Agent"] = UA
        self.robots, self.last, self.offline = {}, {}, offline
        self.log = []

    def _robots(self, netloc, scheme):
        if netloc not in self.robots:
            rp = urllib.robotparser.RobotFileParser()
            try:
                self._wait(netloc, MIN_DELAY)
                r = self.s.get(f"{scheme}://{netloc}/robots.txt", timeout=20)
                self.last[netloc] = time.time()
                ok = r.status_code == 200 and "html" not in r.headers.get("content-type", "")
                rp.parse(r.text.splitlines() if ok else [])
            except requests.RequestException:
                rp.parse([])
            delay = max(MIN_DELAY, float(rp.crawl_delay(UA) or 0))
            self.robots[netloc] = (rp, delay)
        return self.robots[netloc]

    def _wait(self, netloc, delay):
        t = self.last.get(netloc)
        if t and time.time() - t < delay:
            time.sleep(delay - (time.time() - t))

    def get(self, url, cache_name, binary=False):
        path = os.path.join(RAW, cache_name)
        if self.offline:
            if not os.path.exists(path): raise RuntimeError(f"offline and no cache for {url}")
            return open(path, "rb").read() if binary else open(path, encoding="utf-8").read()
        u = urlparse(url)
        rp, delay = self._robots(u.netloc, u.scheme)
        if not rp.can_fetch(UA, url):
            raise RuntimeError(f"robots.txt disallows {url}")
        self._wait(u.netloc, delay)
        r = self.s.get(url, timeout=40)
        self.last[u.netloc] = time.time()
        self.log.append((r.status_code, len(r.content), url))
        r.raise_for_status()
        if r.headers.get("sg-captcha") or "cf-chl" in r.text[:5000]:
            raise RuntimeError(f"bot challenge at {url} - not bypassing")
        os.makedirs(RAW, exist_ok=True)
        open(path, "wb").write(r.content)
        return r.content if binary else r.content.decode(r.encoding or "utf-8", errors="replace")

# ----------------------------------------------------------------------------- helpers
def clean(s):
    if s is None: return ""
    s = html.unescape(re.sub(r"<[^>]+>", " ", str(s)))
    return re.sub(r"\s+", " ", s).strip()

def iso(d):
    return d.astimezone(TZ).isoformat(timespec="seconds")

def to_local(v, all_day_ok=True):
    """icalendar value -> (aware datetime in Regina, all_day)"""
    if isinstance(v, dt.datetime):
        if v.tzinfo is None: v = v.replace(tzinfo=TZ)   # floating time = local
        return v.astimezone(TZ), False
    if isinstance(v, dt.date):
        return dt.datetime(v.year, v.month, v.day, tzinfo=TZ), True
    raise ValueError(v)

# Privacy: never publish support-group / medical / counselling sessions.
PRIVATE_RE = re.compile(r"\b(alcoholics anonymous|narcotics anonymous|al-anon|\bAA\b meeting|grief|bereavement|"
                        r"support group|counsel+ing|therapy|therapist|recovery|sobriety|wellbriety|addiction|"
                        r"overdose|mental health support|cancer support|caregiver support|dementia|alzheimer|"
                        r"prenatal|postpartum|vaccin|immuni[sz]ation|flu shot|health clinic|medical clinic|law clinic|legal clinic|blood pressure|diabetes|"
                        r"sweat lodge|healing circle|crisis|suicide|domestic violence support|elder support|"
                        r"peer support|support circle|support session|hospice|palliative)\b", re.I)
CLOSED_RE = re.compile(r"^\W*(museum |gallery |library |centre )?closed\W*$|^\W*closed\b.*\bholiday", re.I)

CATEGORY_RULES = [
    ("skating", r"\bskat|\brink\b|shinny|stick ?& ?puck"),
    ("festival", r"festival|\bfest\b|beerfest|winterfest|\bfrost\b|carnival"),
    ("market", r"\bmarket\b|bazaar|craft fair|farmers"),
    ("music", r"concert|symphony|\brso\b|orchestra|\bband\b|\bmusic\b|choir|\bjazz|\bdj\b|tribute|\btour\b|\bsongs?\b|\bopera\b|recital|singalong|sing-along|live at"),
    ("sport", r"hockey|basketball|volleyball|\bswim|aquatic|\bgame\b|\bvs\.?\b|tournament|curling|ringette|pickleball|badminton|yoga|fitness|\bgym\b|lacrosse|soccer|football|track|wrestling|\brun\b|dodgeball"),
    ("arts", r"\bart\b|\barts\b|gallery|exhibit|theatre|theater|film|screening|cinema|imax|paint|craft|drag|dance|comedy|ballet|musical|poetry|improv|illusion|magic|museum|lego|crochet|knit|sewing"),
    ("family", r"\bkids?\b|family|families|child|children|school'?s out|storytime|story time|toddler|baby|babies|\bcamp\b|camps|blippi|santa|teen|tween|youth|homeschool|home school"),
    ("education", r"lecture|seminar|workshop|conference|\btalk\b|class\b|course|lifeguard|lifesaving|steam|stem\b|info session|information session|tutorial|learn|webinar|career|résumé|resume|tax|computer|tech help|english|esl|eal|citizenship|3mt"),
    ("worship", r"worship|\bmass\b|prayer|church|\bservice of\b|vespers|bible"),
    ("community", r"community|gathering|potluck|volunteer|smudge|social|meet-?up|club|circle|cafe|café|games? night|mah ?jongg|bingo|chess|cribbage|seniors?|newcomer|celebrat|ceremony|day of|holiday"),
]
CATEGORY_RES = [(c, re.compile(p, re.I)) for c, p in CATEGORY_RULES]

def categorise(title, hint=None, text=""):
    if hint and hint.startswith("!"): return hint[1:]        # forced
    for c, rx in CATEGORY_RES:
        if rx.search(title): return c
    if hint: return hint
    for c, rx in CATEGORY_RES:
        if text and rx.search(text): return c
    return "other"

def cost_of(*texts):
    t = " ".join(x for x in texts if x).lower()
    if not t: return None
    if re.search(r"\bfree\b|no charge|no cost|free admission", t): return "free"
    if re.search(r"\$\s?\d|tickets?\b|admission|\bpaid\b", t): return "paid"
    return None

# ----------------------------------------------------------------------------- geocoder
STREET_TYPES = {"ST": "STREET", "STR": "STREET", "AVE": "AVENUE", "AV": "AVENUE", "DR": "DRIVE", "RD": "ROAD",
                "BLVD": "BOULEVARD", "CRES": "CRESCENT", "CR": "CRESCENT", "PKWY": "PARKWAY", "PKY": "PARKWAY",
                "CRT": "COURT", "CT": "COURT", "PL": "PLACE", "LN": "LANE", "WY": "WAY", "HWY": "HIGHWAY",
                "TRL": "TRAIL", "TERR": "TERRACE", "BAY": "BAY", "GT": "GATE", "LOOP": "LOOP", "MEWS": "MEWS"}
DIRS = {"N": "N", "NORTH": "N", "E": "E", "EAST": "E", "S": "S", "SOUTH": "S", "W": "W", "WEST": "W"}

def ordinal(n):
    n = int(n); suf = "TH" if 10 <= n % 100 <= 20 else {1: "ST", 2: "ND", 3: "RD"}.get(n % 10, "TH")
    return f"{n}{suf}"

def norm_addr(a):
    """'302 Broad St N' / '2530 E ASSINIBOINE AVE' / '2190 12 Ave, Regina, SK S4P 0M5' -> '302 N BROAD STREET'"""
    if not a: return None
    a = a.upper().split(",")[0]
    a = re.sub(r"[.#()]", " ", a); a = re.sub(r"\s+", " ", a).strip()
    m = re.match(r"^(\d+)\s+(.+)$", a)
    if not m: return None
    num, rest = m.groups()
    toks = rest.split()
    d = None
    if toks and toks[0] in DIRS and len(toks) > 1: d = DIRS[toks.pop(0)]
    if toks and toks[-1] in DIRS and len(toks) > 1: d = DIRS[toks.pop()]
    toks = [STREET_TYPES.get(t, t) for t in toks]
    toks = [ordinal(t) if re.fullmatch(r"\d+", t) else t for t in toks]
    return " ".join([num] + ([d] if d else []) + toks)

class Geocoder:
    def __init__(self):
        self.addr = {}
        with open(ADDRESS_POINTS, encoding="utf-8-sig") as f:
            for r in csv.DictReader(f):
                try: self.addr[r["FULLADDRESS"].strip().upper()] = (float(r["LATITUDE"]), float(r["LONGITUDE"]))
                except (ValueError, KeyError): pass
        self.osm = {}
        p = os.path.join(REF, "osm_venues.csv")
        if os.path.exists(p):
            for r in csv.DictReader(open(p, encoding="utf-8")):
                self.osm.setdefault(r["name"].lower(), (float(r["lat"]), float(r["lon"])))
        self.city = {}
        p = os.path.join(REF, "city_amenities.geojson")
        if os.path.exists(p):
            for ft in json.load(open(p))["features"]:
                pr = ft["properties"]; lon, lat = ft["geometry"]["coordinates"][:2]
                self.city.setdefault(pr["NAME"].strip().upper(), (lat, lon, pr.get("ADDRESS")))

    def by_address(self, a):
        n = norm_addr(a)
        if not n: return None, None
        if n in self.addr: return self.addr[n], n
        num, rest = n.split(" ", 1)   # published addresses often omit the N/E quadrant the City uses
        if rest.split(" ")[0] in ("N", "E", "S", "W"): rest = rest.split(" ", 1)[1]
        hits = [f"{num} {d} {rest}" for d in ("N", "E", "S", "W") if f"{num} {d} {rest}" in self.addr]
        if f"{num} {rest}" in self.addr: hits.append(f"{num} {rest}")
        return (self.addr[hits[0]], hits[0]) if len(hits) == 1 else (None, None)

    def by_osm(self, name):
        return self.osm.get(name.lower())

    def by_city(self, name):
        v = self.city.get(name.upper())
        return (v[0], v[1]) if v else None

# Curated public venues: regex on the venue/location text -> (canonical name, street address, lookup)
# Coordinates are never typed in here: they come from the City address points, the City amenities
# layer or OSM (lookup tells which), so every coordinate is traceable to a public dataset.
VENUES = [
    (r"conexus|jacqui shumiatcher|capital auto theatre|convention hall|theatre lobby", "Conexus Arts Centre", "200 Lakeshore Drive", "addr"),
    (r"kramer imax|sask(atchewan)? science centre", "Saskatchewan Science Centre", "2903 Powerhouse Drive", "addr"),
    (r"royal sask(atchewan)? museum|^rsm$", "Royal Saskatchewan Museum", "2445 Albert Street", "addr"),
    (r"co-?operators centre", "The Co-operators Centre (REAL)", "1700 Elphinstone Street", "addr"),
    (r"brandt centre", "Brandt Centre (REAL)", "1700 Elphinstone Street", "addr"),
    (r"lawson aquatic", "Lawson Aquatic Centre", "1717 Elphinstone Street", "addr"),
    (r"regina fieldhouse|^fieldhouse", "Regina Fieldhouse (Sportplex)", "1717 Elphinstone Street", "addr"),
    (r"centre for kinesiology|ckhs", "Centre for Kinesiology, Health & Sport (U of R)", None, "osm:Centre for Kinesiology, Health & Sport"),
    (r"riddell", "Dr. William Riddell Centre (U of R)", None, "osm:Dr. William Riddell Centre"),
    (r"college avenue campus", "University of Regina - College Avenue Campus", None, "osm:University of Regina - College Avenue Campus"),
    (r"university of regina|u of r|uregina", "University of Regina (main campus)", None, "osm:University of Regina"),
    (r"mackenzie art gallery", "MacKenzie Art Gallery", "3475 Albert Street", "addr"),
    (r"globe theatre", "Globe Theatre", "1801 Scarth Street", "osm:Globe Theatre"),
    (r"victoria park|pat fiacco plaza|city square plaza", "Victoria Park / City Square Plaza", "2190 Victoria Avenue", "addr"),
    (r"sandra schmirler", "Sandra Schmirler Leisure Centre", None, "city:SANDRA SCHMIRLER LEISURE CENTRE"),
    (r"north ?west leisure", "North West Leisure Centre", None, "city:NORTH WEST LEISURE CENTRE"),
    (r"ywca", "YWCA Regina", "1861 McIntyre Street", "addr"),
]
VENUE_RES = [(re.compile(p, re.I), n, a, l) for p, n, a, l in VENUES]

def resolve_venue(gc, text):
    for rx, name, addr, look in VENUE_RES:
        if text and rx.search(text):
            ll, meth = None, None
            if look == "addr" and addr:
                ll, _ = gc.by_address(addr); meth = "venue_table+address_point"
            elif look.startswith("osm:"):
                ll = gc.by_osm(look[4:]); meth = "venue_table+osm"
            elif look.startswith("city:"):
                ll = gc.by_city(look[5:]); meth = "venue_table+city_amenity"
            return name, addr, ll, meth
    return None

def geocode(gc, ev, default_venue=None):
    """fills venue_name/address/lat/lon/geocode in place"""
    if ev.get("lat") is not None:
        ev["geocode"] = ev.get("geocode") or "feed"; return
    loc = " ".join(x for x in (ev.get("venue_name"), ev.get("address")) if x)
    hit = resolve_venue(gc, loc)
    if hit and hit[2]:
        ev["venue_name"] = ev.get("venue_name") or hit[0]
        ev["address"] = ev.get("address") or hit[1]
        ev["lat"], ev["lon"] = round(hit[2][0], 6), round(hit[2][1], 6); ev["geocode"] = hit[3]; return
    for cand in (ev.get("address"), ev.get("venue_name")):
        if cand and re.match(r"^\s*\d+\s+\w", cand):
            ll, n = gc.by_address(cand)
            if ll:
                ev["lat"], ev["lon"] = round(ll[0], 6), round(ll[1], 6); ev["geocode"] = "address_point"; ev["address"] = cand; return
    if ev.get("venue_name"):   # City facility names, e.g. "Murray Balfour Arena" -> amenity "MURRAY BALFOUR"
        nm = re.sub(r"\s*\(.*?\)|\b(arena|memorial)\b", "", ev["venue_name"], flags=re.I).strip()
        ll = gc.by_city(nm) or gc.by_city(nm + " MEMORIAL")
        if ll:
            ev["lat"], ev["lon"] = round(ll[0], 6), round(ll[1], 6); ev["geocode"] = "city_amenity"; return
    if default_venue:
        hit = resolve_venue(gc, default_venue)
        if hit and hit[2]:
            ev["venue_name"] = ev.get("venue_name") or hit[0]
            ev["address"] = ev.get("address") or hit[1]
            ev["lat"], ev["lon"] = round(hit[2][0], 6), round(hit[2][1], 6); ev["geocode"] = "source_default"; return
    ev["geocode"] = None

# ----------------------------------------------------------------------------- record
def make(source, native, title, start, end=None, all_day=False, venue=None, address=None, lat=None, lon=None,
         cost=None, url=None, hint=None, text=""):
    title = clean(title)
    return {"id": f"{source}:{native}", "source": source, "title": title,
            "category": categorise(title, hint, clean(text)),
            "start": iso(start), "end": iso(end) if end else None, "all_day": bool(all_day),
            "venue_name": clean(venue) or None, "address": clean(address) or None,
            "lat": lat, "lon": lon, "cost": cost, "url": html.unescape(url) if url else None, "basis": "scheduled",
            "fetched_at": FETCHED_AT, "_text": clean(text)[:600]}

def ics_events(source, ics_text, win, hint=None, default_url=None, keep=None, url_tpl=None):
    cal = icalendar.Calendar.from_ical(ics_text)
    out = []
    for comp in recurring_ical_events.of(cal).between(win[0], win[1]):
        uid = str(comp.get("UID", "")) or hashlib.md5(str(comp.get("SUMMARY")).encode()).hexdigest()[:12]
        s, ad = to_local(comp.decoded("DTSTART"))
        e = None
        if comp.get("DTEND") is not None: e, _ = to_local(comp.decoded("DTEND"))
        title = str(comp.get("SUMMARY", "")); loc = str(comp.get("LOCATION", "") or "")
        desc = str(comp.get("DESCRIPTION", "") or "")
        if str(comp.get("STATUS", "")).upper() == "CANCELLED": continue
        if keep and not keep(title, loc, desc): continue
        lat = lon = None
        try:
            g = comp.get("GEO")
            if g is not None: lat, lon = round(float(g.latitude), 6), round(float(g.longitude), 6)
        except Exception:
            lat = lon = None   # empty GEO; geocoder falls back to venue/address
        recurring = comp.get("RRULE") is not None or comp.get("RECURRENCE-ID") is not None
        native = f"{uid}:{s.strftime('%Y%m%dT%H%M')}" if recurring else uid
        url = str(comp.get("URL", "")) or (url_tpl.format(uid=uid) if url_tpl else default_url)
        out.append(make(source, native, title, s, e, ad, venue=loc or None, lat=lat, lon=lon,
                        cost=cost_of(desc), url=url, hint=hint, text=desc))
    return out

# ----------------------------------------------------------------------------- sources
def src_rpl(h, win):
    """Regina Public Library - official Communico iCal 'subscribe' feed, one per branch (feed caps at 500)."""
    locs = ["396", "462", "395", "3241", "397", "870", "398", "399", "461", "2280", "400", "401", "402", "403"]
    out = []
    for lid in locs:
        q = {"feedType": "ical", "filters": {"location": [lid], "ages": ["all"], "types": ["all"], "term": "", "days": 60}}
        url = "https://rpl.libnet.info/feeds?data=" + base64.b64encode(json.dumps(q, separators=(",", ":")).encode()).decode()
        txt = h.get(url, f"rpl_{lid}.ics")
        def keep(t, loc, d): return not loc.lower().startswith("online")
        evs = ics_events("rpl", txt, win, hint="library", keep=keep, url_tpl="https://rpl.libnet.info/event/{uid}")
        for e in evs:   # "Sunrise Branch - SU-2" -> venue "Sunrise Branch (Regina Public Library)"
            if e["venue_name"]: e["venue_name"] = e["venue_name"].split(" - ")[0].strip() + " (Regina Public Library)"
        out += evs
    for e in out:   # library is the primary category unless the title is clearly music/skating/festival/market
        if e["category"] not in ("music", "skating", "festival", "market"): e["category"] = "library"
    return out

def src_conexus(h, win):
    """Conexus Arts Centre - WordPress The Events Calendar REST API."""
    out, page = [], 1
    while True:
        url = (f"https://conexusartscentre.ca/wp-json/tribe/events/v1/events?per_page=50&page={page}"
               f"&start_date={win[0]:%Y-%m-%d}&end_date={win[1]:%Y-%m-%d}")
        d = json.loads(h.get(url, f"conexus_p{page}.json"))
        for e in d.get("events", []):
            tzn = e.get("timezone") or "America/Regina"
            m = re.fullmatch(r"UTC([+-]\d{1,2})(?::?(\d{2}))?", tzn)
            tz = dt.timezone(dt.timedelta(hours=int(m.group(1)), minutes=int(m.group(2) or 0) * (1 if int(m.group(1)) >= 0 else -1))) if m else ZoneInfo(tzn)
            s = dt.datetime.fromisoformat(e["start_date"]).replace(tzinfo=tz)
            en = dt.datetime.fromisoformat(e["end_date"]).replace(tzinfo=tz) if e.get("end_date") else None
            v = e.get("venue") if isinstance(e.get("venue"), dict) else {}
            lat = float(v["geo_lat"]) if v.get("geo_lat") else None
            lon = float(v["geo_lng"]) if v.get("geo_lng") else None
            vn = clean(v.get("venue")) or "Conexus Arts Centre"
            if "conexus" not in vn.lower(): vn = f"{vn}, Conexus Arts Centre"
            out.append(make("conexus", e["id"], e["title"], s, en, e.get("all_day"), venue=vn,
                            address=v.get("address"), lat=lat, lon=lon,
                            cost=cost_of(e.get("cost"), e.get("description")), url=e.get("url"), hint="arts",
                            text=e.get("description", "")))
        if page >= int(d.get("total_pages") or 1): break
        page += 1
    return out

def src_squarespace(h, win, source, base, path, hint):
    out, url, n = [], f"{base}{path}?format=json", 0
    while url and n < 5:
        d = json.loads(h.get(url, f"{source}_p{n}.json"))
        for it in (d.get("upcoming") or []) + (d.get("items") or []):
            s = dt.datetime.fromtimestamp(it["startDate"] / 1000, TZ)
            e = dt.datetime.fromtimestamp(it["endDate"] / 1000, TZ) if it.get("endDate") else None
            if (e or s) < win[0] or s > win[1]: continue
            loc = it.get("location") or {}
            lat = loc.get("markerLat") or loc.get("mapLat"); lon = loc.get("markerLng") or loc.get("mapLng")
            out.append(make(source, it["id"], it["title"], s, e, False, venue=loc.get("addressTitle"),
                            address=loc.get("addressLine1"), lat=round(lat, 6) if lat else None,
                            lon=round(lon, 6) if lon else None, cost=cost_of(it.get("excerpt")),
                            url=urljoin(base, it.get("fullUrl", "")),
                            hint="!arts" if "IMAX" in (it.get("tags") or []) + (it.get("categories") or []) else hint,
                            text=" ".join((it.get("categories") or []) + (it.get("tags") or []))))
        pg = d.get("pagination") or {}
        nxt = pg.get("nextPageUrl") if pg.get("nextPage") else None
        # upcoming list is complete on page 1 for events collections; paging walks into the past - stop.
        url = None if d.get("upcoming") is not None else (urljoin(base, nxt) if nxt else None); n += 1
    return out

def src_cougars(h, win):
    """U of R Cougars athletics - Sidearm Sports public calendar.ics; home games in Regina only."""
    txt = h.get("https://cougarsandrams.com/calendar.ashx/calendar.ics?sport_id=0", "cougars.ics")
    def keep(t, loc, d): return loc.lower().startswith("regina")
    evs = ics_events("cougars", txt, win, hint="!sport", keep=keep)
    for e in evs:
        e["title"] = re.sub(r"^\[[WLT]\]\s*", "", e["title"])
        if e["venue_name"]: e["venue_name"] = re.sub(r"^Regina,\s*Sask\.,\s*", "", e["venue_name"])
        e["cost"] = "paid" if "showpass" in e["_text"].lower() or "tickets" in e["_text"].lower() else None
    return evs

def src_uregina(h, win):
    """University of Regina public events - official current.ics (+ current.json for links / 'free' flag)."""
    txt = h.get("https://www.uregina.ca/events/_data/current.ics", "uregina.ics")
    meta = {}
    try:
        for e in json.loads(h.get("https://www.uregina.ca/events/_data/current.json", "uregina.json"))["events"]:
            free = any("free" in (a.get("text") or "").lower() for a in e.get("additionDetails", []))
            meta[e["id"]] = (urljoin("https://www.uregina.ca", e.get("url", "")), "free" if free else None,
                             ", ".join(e.get("filter1") or []))
    except Exception as ex:
        print("  uregina json:", ex)
    evs = ics_events("uregina", txt, win, hint="education")
    for e in evs:
        uid = e["id"].split(":")[1]
        if uid in meta:
            e["url"] = e["url"] or meta[uid][0]; e["cost"] = e["cost"] or meta[uid][1]
            e["category"] = categorise(e["title"], "education", meta[uid][2])
        e["venue_name"] = e["venue_name"] or "University of Regina (main campus)"
    return evs

def src_rsm(h, win):
    """Royal Saskatchewan Museum - JSON endpoint behind the museum's own public events calendar."""
    d = json.loads(h.get(f"https://royalsaskmuseum.ca/api/event/data?start={win[0]:%Y-%m-%d}&end={win[1]:%Y-%m-%d}", "rsm.json"))
    out = []
    for it in d:
        ed = it.get("eventData") or {}
        if ed.get("cancelled"): continue
        if (ed.get("location") or "rsm") != "rsm": continue   # T.rex Discovery Centre is in Eastend, not Regina
        s = dt.datetime.fromisoformat(it["start"]).replace(tzinfo=TZ)
        e = dt.datetime.fromisoformat(it["end"]).replace(tzinfo=TZ) if it.get("end") else None
        out.append(make("rsm", f"{it['id']}:{s:%Y%m%dT%H%M}", it["title"], s, e, it.get("allDay"),
                        venue="Royal Saskatchewan Museum", cost=cost_of(ed.get("description")),
                        url=urljoin("https://royalsaskmuseum.ca", ed.get("url") or "/visit/events"),
                        hint="family", text=ed.get("description", "")))
    return out

def src_mec(h, win, source, url, hint):
    """WordPress Modern Events Calendar iCal feed (?mec-ical-feed=1)."""
    return ics_events(source, h.get(url, f"{source}.ics"), win, hint=hint)

def src_mycalendar(h, win, source, url, hint):
    return ics_events(source, h.get(url, f"{source}.ics"), win, hint=hint)

def src_ticketmaster(h, win):
    """Optional: Ticketmaster Discovery API (needs free key in TICKETMASTER_API_KEY; terms require attribution)."""
    key = os.environ.get("TICKETMASTER_API_KEY")
    if not key: raise RuntimeError("TICKETMASTER_API_KEY not set - skipped")
    out = []
    for page in range(5):
        url = ("https://app.ticketmaster.com/discovery/v2/events.json?countryCode=CA&stateCode=SK&city=Regina&size=100"
               f"&page={page}&startDateTime={win[0].astimezone(dt.timezone.utc):%Y-%m-%dT%H:%M:%SZ}"
               f"&endDateTime={win[1].astimezone(dt.timezone.utc):%Y-%m-%dT%H:%M:%SZ}&apikey={key}")
        d = json.loads(h.get(url, f"ticketmaster_p{page}.json"))
        for e in (d.get("_embedded") or {}).get("events", []):
            st = e.get("dates", {}).get("start", {})
            if st.get("dateTime"): s = dt.datetime.fromisoformat(st["dateTime"].replace("Z", "+00:00")); ad = False
            elif st.get("localDate"): s = dt.datetime.fromisoformat(st["localDate"]).replace(tzinfo=TZ); ad = True
            else: continue
            v = ((e.get("_embedded") or {}).get("venues") or [{}])[0]
            loc = v.get("location") or {}
            seg = ((e.get("classifications") or [{}])[0].get("segment") or {}).get("name", "")
            out.append(make("ticketmaster", e["id"], e["name"], s, None, ad, venue=v.get("name"),
                            address=(v.get("address") or {}).get("line1"),
                            lat=float(loc["latitude"]) if loc.get("latitude") else None,
                            lon=float(loc["longitude"]) if loc.get("longitude") else None,
                            cost="paid", url=e.get("url"), hint={"Music": "music", "Sports": "sport", "Arts & Theatre": "arts"}.get(seg), text=seg))
        if page + 1 >= (d.get("page") or {}).get("totalPages", 1): break
    return out

# --- City of Regina HTML pages (no feed exists; facts only, one page each) ---------------------
MONTHS = {m: i for i, m in enumerate(["january", "february", "march", "april", "may", "june", "july", "august",
                                       "september", "october", "november", "december"], 1)}
WEEKDAYS = {d: i for i, d in enumerate(["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"])}
ABBR_WD = {"mon": 0, "tue": 1, "tues": 1, "wed": 2, "thu": 3, "thur": 3, "thurs": 3, "fri": 4, "sat": 5, "sun": 6}

def infer_date(month, day, weekday=None, today=None):
    """Pick the year (this, next or previous) that matches the stated weekday and is nearest today.
    Returns None when the weekday does not fit - better no event than a fabricated one."""
    today = today or dt.date.today()
    cands = []
    for y in (today.year - 1, today.year, today.year + 1):
        try: d = dt.date(y, month, day)
        except ValueError: continue
        if weekday is not None and d.weekday() != weekday: continue
        cands.append(d)
    return min(cands, key=lambda d: abs((d - today).days)) if cands else None

def parse_time_range(s):
    """'6 to 8 p.m.' / '10:30 a.m. to 12:30 p.m.' / '1:30 o 4 p.m.' -> ((h,m),(h,m))"""
    s = s.lower().replace("noon", "12 p.m.")
    m = re.search(r"(\d{1,2})(?::(\d{2}))?\s*(a\.?m\.?|p\.?m\.?)?\s*(?:to|o|-|–)\s*(\d{1,2})(?::(\d{2}))?\s*(a\.?m\.?|p\.?m\.?)", s)
    if not m: return None
    h1, m1, ap1, h2, m2, ap2 = m.groups()
    def to24(h, mi, ap):
        h = int(h) % 12 + (12 if ap.startswith("p") else 0); return h, int(mi or 0)
    end = to24(h2, m2, ap2)
    if ap1: start = to24(h1, m1, ap1)
    else:
        start = to24(h1, m1, ap2)
        if start > end: start = to24(h1, m1, "am")
    return start, end

def html_blocks(page, section_title):
    """yield (summary, inner_html) for <details> inside the accordion group titled section_title"""
    i = page.find(f"<h2>{section_title}</h2>")
    if i < 0: return
    j = page.find('class="ap-sec"', i + 10)
    chunk = page[i: j if j > 0 else None]
    for m in re.finditer(r"<summary[^>]*>(.*?)</summary>(.*?)</details>", chunk, re.S):
        yield clean(m.group(1)), m.group(2)

def src_city_public_skate(h, win, page=None):
    """Indoor arena free public skates from regina.ca/rinks (weekly patterns + dated School's Out skates)."""
    page = page or h.get("https://www.regina.ca/parks-recreation-culture/recreation-facilities/skating-rinks/", "city_rinks.html")
    out, today = [], win[0].date()
    for arena, body in html_blocks(page, "Indoor Arenas"):
        addr_m = re.search(r"<a [^>]*>([^<]*\d[^<]*)</a>", body)
        addr = clean(addr_m.group(1)) if addr_m else None
        paras = [clean(p) for p in re.findall(r"<(?:p|li)[^>]*>(.*?)</(?:p|li)>", body, re.S)]
        closed = set()
        for p in paras:
            for wd, mo, dd in re.findall(r"(monday|tuesday|wednesday|thursday|friday|saturday|sunday),\s+([a-z]+)\s+(\d{1,2})", p.lower()) if p.lower().startswith("closed") else []:
                d = infer_date(MONTHS.get(mo, 0) or 1, int(dd), WEEKDAYS[wd], today) if mo in MONTHS else None
                if d: closed.add(d)
        section = "Public Skate"
        for p in paras:
            pl = p.lower()
            if pl.startswith("closed"): continue
            if pl.rstrip(":").endswith("free skates") or (pl.endswith(":") and "from" not in pl):
                section = p.rstrip(":").strip(); continue
            # weekly pattern: "[Label:] Wednesdays from 6 to 8 p.m. (October 7 to March 17)"
            wm = re.search(r"^(?:(.+?):\s*)?(mondays|tuesdays|wednesdays|thursdays|fridays|saturdays|sundays)\s+from\s+(.+?)\s*\(([a-z]+)\s+(\d{1,2})\s+to\s+([a-z]+)\s+(\d{1,2})\)", pl)
            if wm:
                label = p.split(":")[0].strip() if wm.group(1) else "Public Skate"
                wd = WEEKDAYS[wm.group(2)[:-1]]; tr = parse_time_range(wm.group(3))
                if not tr or wm.group(4) not in MONTHS or wm.group(6) not in MONTHS: continue
                s_mo, s_d, e_mo, e_d = MONTHS[wm.group(4)], int(wm.group(5)), MONTHS[wm.group(6)], int(wm.group(7))
                season_start = dt.date(today.year if s_mo <= today.month + 2 else today.year - 1, s_mo, s_d)
                season_end = dt.date(season_start.year + (1 if e_mo < s_mo else 0), e_mo, e_d)
                d = max(season_start, today)
                while d.weekday() != wd: d += dt.timedelta(days=1)
                while d <= min(season_end, win[1].date()):
                    if d not in closed:
                        s = dt.datetime(d.year, d.month, d.day, *tr[0], tzinfo=TZ)
                        e = dt.datetime(d.year, d.month, d.day, *tr[1], tzinfo=TZ)
                        out.append(make("city_public_skate", f"{slug(arena)}:{slug(label)}:{s:%Y%m%dT%H%M}",
                                        f"{label} - {arena}", s, e, venue=arena, address=addr, cost="free",
                                        url="https://www.regina.ca/parks-recreation-culture/recreation-facilities/skating-rinks/",
                                        hint="!skating"))
                    d += dt.timedelta(days=7)
                continue
            # dated: "Thursday, December 24, from 1:15 to 3:15 p.m."
            dm = re.search(r"^(monday|tuesday|wednesday|thursday|friday|saturday|sunday),\s+([a-z]+)\s+(\d{1,2}),?\s+from\s+(.+)$", pl)
            if dm and dm.group(2) in MONTHS:
                d = infer_date(MONTHS[dm.group(2)], int(dm.group(3)), WEEKDAYS[dm.group(1)], today)
                tr = parse_time_range(dm.group(4))
                if not d or not tr or not (win[0].date() <= d <= win[1].date()): continue
                s = dt.datetime(d.year, d.month, d.day, *tr[0], tzinfo=TZ); e = dt.datetime(d.year, d.month, d.day, *tr[1], tzinfo=TZ)
                lab = section.replace("Free Skates", "Free Skate")
                out.append(make("city_public_skate", f"{slug(arena)}:{slug(lab)}:{s:%Y%m%dT%H%M}", f"{lab} - {arena}",
                                s, e, venue=arena, address=addr, cost="free",
                                url="https://www.regina.ca/parks-recreation-culture/recreation-facilities/skating-rinks/", hint="!skating"))
    return out, page

def slug(s): return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")

REC_CENTRES = [("sandraschmirler", "Sandra Schmirler Leisure Centre", "city:SANDRA SCHMIRLER LEISURE CENTRE"),
               ("fieldhouse", "Regina Fieldhouse (Sportplex)", "addr:1717 Elphinstone Street"),
               ("lawson", "Lawson Aquatic Centre (Sportplex)", "addr:1717 Elphinstone Street"),
               ("northwest", "North West Leisure Centre", "city:NORTH WEST LEISURE CENTRE")]
FACILITY_HOURS = re.compile(r"closed|hot tub|sauna|strength|conditioning|weight room|fitness centre|track - open|walking track", re.I)

def src_city_rec(h, win, gc):
    """City leisure centres - 'seven days' schedule widget at recreation.regina.ca (7-day horizon only)."""
    out = []
    for key, name, look in REC_CENTRES:
        page = h.get(f"https://recreation.regina.ca/{key}/sevendays", f"rec_{key}.html")
        tabs = {m.group(1): clean(m.group(2)) for m in re.finditer(r'aria-controls="(tab-day\d+-content)"[^>]*>\s*([^<]+)<', page)}
        if look.startswith("city:"): ll = gc.by_city(look[5:])
        else: ll, _ = gc.by_address(look[5:])
        for pid, label in tabs.items():
            m = re.match(r"([A-Za-z]{3}),\s*([A-Za-z]{3})\s+(\d{1,2})", label)
            if not m: continue
            mon = [k for k in MONTHS if k.startswith(m.group(2).lower())][0]
            d = infer_date(MONTHS[mon], int(m.group(3)), ABBR_WD[m.group(1).lower()], win[0].date())
            if not d: continue
            i = page.find(f'id="{pid}"'); j = page.find('id="tab-day', i + 10)
            for row in re.findall(r"<tr>\s*(.*?)</tr>", page[i: j if j > 0 else None], re.S):
                tds = [clean(x) for x in re.findall(r"<td[^>]*>(.*?)</td>", row, re.S)]
                if len(tds) < 4: continue
                st, en, prog, fac = tds[:4]
                if FACILITY_HOURS.search(prog): continue
                try:
                    s = dt.datetime.combine(d, dt.datetime.strptime(st, "%I:%M %p").time(), TZ)
                    e = dt.datetime.combine(d, dt.datetime.strptime(en, "%I:%M %p").time(), TZ)
                except ValueError: continue
                registered = prog.endswith("*")
                title = prog.rstrip("*").strip() + (" (registered program)" if registered else "")
                out.append(make("city_rec", f"{key}:{slug(prog)}:{s:%Y%m%dT%H%M}", f"{title} - {name}", s, e,
                                venue=f"{name} - {fac}" if fac else name, lat=round(ll[0], 6) if ll else None,
                                lon=round(ll[1], 6) if ll else None, cost="paid",
                                url=f"https://recreation.regina.ca/{key}/sevendays",
                                hint="education" if registered else "sport"))
                out[-1]["geocode"] = "city_amenity" if look.startswith("city:") else "address_point"
    return out

# ----------------------------------------------------------------------------- rinks
def build_rinks(h, gc, page):
    """Outdoor rinks: City open data (ParksAndAmenities layer 1) + status/schedule table from regina.ca/rinks."""
    url = ("https://opengis.regina.ca/arcgis/rest/services/OpenData/ParksAndAmenities/MapServer/1/query?"
           "where=1%3D1&outFields=NAME,ASSET_TYPE,ADDRESS,DETAILS,ASSET_OWNER,GISID&outSR=4326&f=geojson&resultRecordCount=2000")
    try:
        gj = json.loads(h.get(url, "city_amenities.geojson"))
        json.dump(gj, open(os.path.join(REF, "city_amenities.geojson"), "w"))
    except Exception as ex:
        print("  amenities refresh failed, using cached ref:", ex)
        gj = json.load(open(os.path.join(REF, "city_amenities.geojson")))
    # status table rows
    rows = []
    if page:
        for region, body in html_blocks(page, "Outdoor Rink Locations"):
            for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", body, re.S):
                tds = re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)
                if len(tds) < 4: continue
                cells = [clean(re.sub(r"<br\s*/?>|</p>|</li>", " | ", c)) for c in tds]
                if cells[0].lower() == "name": continue
                split = lambda v: [x.strip() for x in v.split("|") if x.strip()]
                types, stats = split(cells[2]), split(cells[3])
                cells[2] = ", ".join(types)
                cells[3] = ("Open" if any(x.lower().startswith("open") for x in stats) else (stats[0] if stats else None))
                per_type = dict(zip(types, stats)) if len(types) == len(stats) else None
                rows.append({"region": region, "name": cells[0], "address": cells[1], "types": cells[2],
                             "status": cells[3], "shelter_schedule": tidy_sched(cells[4]) if len(cells) > 4 else None,
                             "association": cells[5] if len(cells) > 5 else None,
                             "ohl_site": (cells[6] if len(cells) > 6 else "") in ("✓", "Y", "Yes"), "status_by_type": per_type})
    by_addr = {norm_addr(r["address"]): r for r in rows if norm_addr(r["address"])}
    feats, used = [], set()
    RINK_TYPES = {"OUTDOOR RINK BOARDED": "boarded", "OUTDOOR RINK UNBOARDED": "non-boarded",
                  "OUTDOOR RINK SHELTER": "shelter", "SPEED SKATING": "speed skating oval", "ARENA": "indoor arena"}
    for ft in gj["features"]:
        p = ft["properties"]
        if p["ASSET_TYPE"] not in RINK_TYPES: continue
        r = by_addr.get(norm_addr(p.get("ADDRESS"))) or fuzzy_row(rows, p.get("ADDRESS"))
        if r is None:   # fall back to name match ("MCMURCHY PARK" vs "McMurchy Park")
            r = next((x for x in rows if x["name"].upper().split(" (")[0] == p["NAME"].strip().upper()), None)
        if r: used.add(id(r))
        feats.append({"type": "Feature", "geometry": ft["geometry"], "properties": {
            "name": p["NAME"].strip().title(), "asset_type": p["ASSET_TYPE"], "kind": RINK_TYPES[p["ASSET_TYPE"]],
            "address": p.get("ADDRESS"), "gisid": p.get("GISID"), "owner": p.get("ASSET_OWNER"),
            "status": r["status"] if r else None, "status_types": r["types"] if r else None,
            "status_by_type": r["status_by_type"] if r else None,
            "supervised_shelter_schedule": r["shelter_schedule"] if r else None,
            "community_association": r["association"] if r else None, "ohl_site": r["ohl_site"] if r else None,
            "status_source": "regina.ca/rinks" if r else None, "geometry_source": "City of Regina Open Data ParksAndAmenities/1",
            "fetched_at": FETCHED_AT}})
    for r in rows:   # rinks on the status page with no open-data point: geocode the published address
        if id(r) in used: continue
        ll, _ = gc.by_address(r["address"])
        if not ll:
            hit = resolve_venue(gc, r["name"]); ll = hit[2] if hit else gc.by_osm(r["name"].split(" (")[0])
        feats.append({"type": "Feature", "geometry": {"type": "Point", "coordinates": [ll[1], ll[0]]} if ll else None,
                      "properties": {"name": r["name"], "asset_type": None, "kind": "outdoor rink (status page only)",
                                     "address": r["address"], "status": r["status"], "status_types": r["types"],
                                     "supervised_shelter_schedule": r["shelter_schedule"], "community_association": r["association"],
                                     "ohl_site": r["ohl_site"], "status_source": "regina.ca/rinks",
                                     "geometry_source": "City address points" if ll else None, "fetched_at": FETCHED_AT}})
    return {"type": "FeatureCollection", "name": "regina_rinks", "features": feats}, rows

def tidy_sched(v):
    """'Mon - Fri: | 6 p.m. - 9 p.m. | Sat & Sun: | 1 p.m. - 5 p.m. |' -> 'Mon - Fri: 6 p.m. - 9 p.m.; Sat & Sun: 1 p.m. - 5 p.m.'"""
    groups = []
    for piece in [x.strip() for x in v.split("|") if x.strip()]:
        if piece.endswith(":") or not groups: groups.append([piece])
        else: groups[-1].append(piece)
    return "; ".join(g[0] + " " + ", ".join(g[1:]) if len(g) > 1 else g[0] for g in groups) or None

def _strip_dir(n):
    t = n.split(" "); return " ".join([t[0]] + [x for x in t[1:] if x not in ("N", "E", "S", "W")])

def fuzzy_row(rows, addr):
    """same house number, street name ignoring quadrant and allowing a typo (e.g. 'Dorion' vs 'Doiron')"""
    import difflib
    n = norm_addr(addr)
    if not n: return None
    a = _strip_dir(n); best = None
    for r in rows:
        m = norm_addr(r["address"])
        if not m: continue
        b = _strip_dir(m)
        if a.split(" ")[0] != b.split(" ")[0]: continue
        ratio = difflib.SequenceMatcher(None, a, b).ratio()
        if ratio >= 0.85 and (best is None or ratio > best[0]): best = (ratio, r)
    return best[1] if best else None

# ----------------------------------------------------------------------------- dedupe
SOURCE_RANK = {"conexus": 1, "rsm": 1, "sasksciencecentre": 1, "rpl": 1, "cougars": 1, "city_public_skate": 1,
               "city_rec": 1, "ywca": 1, "uregina": 2, "nrgi": 2, "ticketmaster": 3}

def dedupe(evs):
    best = {}
    for e in evs:
        t = re.sub(r"[^a-z0-9]", "", e["title"].lower())[:32]
        place = f"{round(e['lat'], 3)},{round(e['lon'], 3)}" if e.get("lat") is not None else (e.get("venue_name") or "").lower()[:20]
        k = (t, e["start"][:13], place)
        if k not in best or SOURCE_RANK.get(e["source"], 5) < SOURCE_RANK.get(best[k]["source"], 5):
            if k in best: e.setdefault("also_in", []).append(best[k]["id"])
            best[k] = e
        else:
            best[k].setdefault("also_in", []).append(e["id"])
    seen, out = set(), []
    for e in best.values():   # identical id twice (same feed listed twice) -> keep first
        if e["id"] in seen: continue
        seen.add(e["id"]); out.append(e)
    return out

# ----------------------------------------------------------------------------- main
FETCHED_AT = dt.datetime.now(TZ).isoformat(timespec="seconds")

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=60)
    ap.add_argument("--no-html", action="store_true")
    ap.add_argument("--offline", action="store_true")
    a = ap.parse_args()
    now = dt.datetime.now(TZ).replace(minute=0, second=0, microsecond=0)
    win = (now.replace(hour=0), now.replace(hour=0) + dt.timedelta(days=a.days))
    global FETCHED_AT
    if a.offline and os.path.isdir(RAW):   # re-parse: keep the time the cached responses were actually fetched
        FETCHED_AT = dt.datetime.fromtimestamp(max(os.path.getmtime(os.path.join(RAW, f)) for f in os.listdir(RAW)), TZ).isoformat(timespec="seconds")
    h = Polite(offline=a.offline); gc = Geocoder()
    report, allev, rink_page = {}, [], None

    def run(name, fn, default_venue=None):
        t0 = time.time()
        try:
            evs = fn()
            for e in evs: geocode(gc, e, default_venue)
            report[name] = {"ok": True, "events": len(evs), "secs": round(time.time() - t0, 1)}
            allev.extend(evs); print(f"  {name:22s} {len(evs):5d} events")
        except Exception as ex:
            report[name] = {"ok": False, "error": str(ex)[:300]}; print(f"  {name:22s} FAILED: {ex}")

    print(f"window {win[0]:%Y-%m-%d} .. {win[1]:%Y-%m-%d}")
    run("rpl", lambda: src_rpl(h, win))
    run("conexus", lambda: src_conexus(h, win), "Conexus Arts Centre")
    run("sasksciencecentre", lambda: src_squarespace(h, win, "sasksciencecentre", "https://www.sasksciencecentre.com", "/events-calendar", "family"), "Saskatchewan Science Centre")
    run("cougars", lambda: src_cougars(h, win))
    run("uregina", lambda: src_uregina(h, win), "University of Regina")
    run("rsm", lambda: src_rsm(h, win), "Royal Saskatchewan Museum")
    run("ywca", lambda: src_mec(h, win, "ywca", "https://ywcaregina.com/?mec-ical-feed=1", "community"))
    run("nrgi", lambda: src_mycalendar(h, win, "nrgi", "https://nrgi.ca/feed/my-calendar-ics/", "community"))
    run("ticketmaster", lambda: src_ticketmaster(h, win))
    if not a.no_html:
        def skate():
            nonlocal rink_page
            evs, rink_page = src_city_public_skate(h, win); return evs
        run("city_public_skate", skate)
        run("city_rec", lambda: src_city_rec(h, win, gc))

    # privacy + window filter
    dropped = Counter(); kept = []
    for e in allev:
        txt = f"{e['title']} {e.get('_text', '')}"
        if not e["title"]: dropped["no_title"] += 1; continue
        if PRIVATE_RE.search(txt): dropped["privacy_filter"] += 1; continue
        if CLOSED_RE.search(e["title"]): dropped["closure_notice"] += 1; continue
        s = dt.datetime.fromisoformat(e["start"]); en = dt.datetime.fromisoformat(e["end"]) if e["end"] else s
        if en < win[0] or s > win[1]: dropped["outside_window"] += 1; continue
        kept.append(e)
    evs = dedupe(kept)
    dropped["duplicates"] = len(kept) - len(evs)
    evs.sort(key=lambda e: (e["start"], e["source"], e["title"]))
    with open(os.path.join(HERE, "events.jsonl"), "w") as f:
        for e in evs:
            e.pop("_text", None)
            f.write(json.dumps(e, ensure_ascii=False) + "\n")

    rinks = None
    if not a.no_html or a.offline:
        try:
            if rink_page is None and not a.no_html:
                rink_page = h.get("https://www.regina.ca/parks-recreation-culture/recreation-facilities/skating-rinks/", "city_rinks.html")
            gjr, rows = build_rinks(h, gc, rink_page)
            json.dump(gjr, open(os.path.join(HERE, "rinks.geojson"), "w"), indent=1)
            st = Counter(f["properties"]["status"] for f in gjr["features"])
            rinks = {"features": len(gjr["features"]), "status_rows_on_page": len(rows), "status_counts": dict(st),
                     "kinds": dict(Counter(f["properties"]["kind"] for f in gjr["features"]))}
            print(f"  rinks.geojson          {len(gjr['features'])} features; status {dict(st)}")
        except Exception as ex:
            print("  rinks FAILED:", ex); rinks = {"error": str(ex)}

    by_src = Counter(e["source"] for e in evs); by_cat = Counter(e["category"] for e in evs)
    geo = sum(1 for e in evs if e.get("lat") is not None)
    summary = {"generated": FETCHED_AT, "window": [iso(win[0]), iso(win[1])], "events": len(evs),
               "geocoded_pct": round(100 * geo / max(1, len(evs)), 1),
               "geocode_methods": dict(Counter(e.get("geocode") or "none" for e in evs)),
               "by_source": dict(by_src.most_common()), "by_category": dict(by_cat.most_common()),
               "by_source_category": {s: dict(Counter(e["category"] for e in evs if e["source"] == s).most_common()) for s in by_src},
               "dropped": dict(dropped), "sources": report, "rinks": rinks,
               "http": [{"status": s, "bytes": b, "url": re.sub(r"apikey=[^&]+", "apikey=***", u)} for s, b, u in h.log]}
    json.dump(summary, open(os.path.join(HERE, "summary.json"), "w"), indent=1)
    write_summary_md(summary)
    print(json.dumps({k: summary[k] for k in ("events", "geocoded_pct", "by_source", "by_category", "dropped")}, indent=1))

def write_summary_md(sm):
    cats = [c for c, _ in CATEGORY_RULES] + ["library", "other"]
    cats = [c for c in cats if c in sm["by_category"]]
    L = [f"# Regina community events - run summary", "",
         f"Generated {sm['generated']}; window {sm['window'][0][:10]} to {sm['window'][1][:10]}.", "",
         f"**{sm['events']} events**, {sm['geocoded_pct']}% geocoded "
         f"({', '.join(f'{k}: {v}' for k, v in sm['geocode_methods'].items())}).", "",
         "| source | total | " + " | ".join(cats) + " |", "|---|---:|" + "---:|" * len(cats)]
    for src, n in sm["by_source"].items():
        bc = sm["by_source_category"][src]
        L.append(f"| {src} | {n} | " + " | ".join(str(bc.get(c, "")) for c in cats) + " |")
    L.append("| **all** | **%d** | " % sm["events"] + " | ".join(f"**{sm['by_category'].get(c, 0)}**" for c in cats) + " |")
    L += ["", "Dropped before output: " + ", ".join(f"{k} {v}" for k, v in sm["dropped"].items()) + ".", "",
          "Source status this run:", ""]
    for k, v in sm["sources"].items():
        L.append(f"- {k}: " + (f"ok, {v['events']} raw events" if v.get("ok") else f"not collected - {v.get('error')}"))
    if sm.get("rinks"):
        L += ["", f"rinks.geojson: {sm['rinks']}"]
    open(os.path.join(HERE, "summary.md"), "w").write("\n".join(L) + "\n")

if __name__ == "__main__":
    main()
