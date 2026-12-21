#!/usr/bin/env python3
"""Collect REAL weekly service times and public congregational events for Regina
places of worship, to replace "typical hours by tradition" estimates in the
community-halo layer.

Run with the events venv:
  /home/ubuntu/claude/living-regina/.geo/regina/events/.venv/bin/python \
      cities/regina/halo/schedules.py [--offline] [--no-sites]

Outputs (in .geo/regina/halo/schedules/):
  weekly.csv      stated weekly recurring slots, matched to a congregation bn
  events.jsonl    dated public events in the next 60 days from feeds
  matches.csv     every source-name -> bn match with method + confidence
  unmatched.csv   schedules/events that could not be matched (for review)
  fetch_log.csv   every HTTP request (status, bytes, url) and robots decisions
  README.md       sources, method, counts, per-congregation results, gaps
  raw/            cached responses (re-run with --offline to reparse)

Rules: honest UA, robots.txt honoured (incl. Crawl-delay), >= 2.5 s between
requests per host, no logins, never bypass Cloudflare / captchas, and never
fabricate a time: a slot is written only when a source states a day AND a time.
"""
import argparse, csv, datetime as dt, hashlib, html, json, os, re, sys, time
import urllib.robotparser
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from threading import Lock
from urllib.parse import urlparse, urljoin, quote
from zoneinfo import ZoneInfo

import requests
import icalendar
import recurring_ical_events

ROOT = "/home/ubuntu/claude/living-regina"
CONG = f"{ROOT}/.geo/regina/halo/congregations.csv"
WEBURL = f"{ROOT}/.geo/regina/halo/work/weburl.csv"       # CRA T3010 website field (read-only)
OUT = f"{ROOT}/.geo/regina/halo/schedules"
RAW = f"{OUT}/raw"
TZ = ZoneInfo("America/Regina")
UA = "ReginaCommunityEventsCollector/0.1 (non-commercial civic map research)"
MIN_DELAY = 2.5
WINDOW_DAYS = 60
DEFAULT_MIN = 90

DAYS = ["sunday", "monday", "tuesday", "wednesday", "thursday", "friday", "saturday"]
DAY_IDX = {d: i for i, d in enumerate(DAYS)}
LANGS = ["English", "French", "Français", "Polish", "Latin", "Tagalog", "Filipino", "Vietnamese", "Spanish",
         "Portuguese", "Ukrainian", "Korean", "Chinese", "Mandarin", "Cantonese", "Italian", "Malayalam",
         "Syro-Malabar", "German", "Arabic", "Tamil", "Hindi", "Punjabi", "Romanian", "Greek", "Serbian",
         "Amharic", "Tigrinya", "Karen", "Igbo", "Yoruba", "Croatian", "Hungarian", "Slovak", "Lao", "Thai"]


# ============================================================================ HTTP
class Blocked(Exception):
    pass


class Polite:
    """Per-host politeness: robots.txt (RFC 9309), Crawl-delay, >= MIN_DELAY, captcha detection."""

    def __init__(self, offline=False):
        self.s = requests.Session()
        self.s.headers["User-Agent"] = UA
        self.robots, self.last, self.offline = {}, {}, offline
        self.locks = defaultdict(Lock)
        self.log, self.robots_notes = [], {}
        self.loglock = Lock()

    def _wait(self, host, delay):
        t = self.last.get(host)
        if t and time.time() - t < delay:
            time.sleep(delay - (time.time() - t))

    def _robots(self, scheme, host):
        key = f"{scheme}://{host}"
        if key in self.robots:
            return self.robots[key]
        rp = urllib.robotparser.RobotFileParser()
        note = ""
        try:
            self._wait(host, MIN_DELAY)
            r = self.s.get(f"{scheme}://{host}/robots.txt", timeout=20, allow_redirects=True)
            self.last[host] = time.time()
            body = r.text or ""
            if _challenge(r):
                rp.disallow_all = True; note = f"robots.txt answered with a bot challenge ({r.status_code}) - treated as blocked"
            elif r.status_code >= 500:
                rp.disallow_all = True; note = f"robots.txt {r.status_code} - treated as disallow (RFC 9309)"
            elif r.status_code >= 400:
                rp.parse([]); note = f"robots.txt {r.status_code} - no rules (RFC 9309 4xx)"
            elif "html" in r.headers.get("content-type", "") and "user-agent" not in body.lower():
                rp.parse([]); note = "no robots.txt (HTML page returned) - no rules"
            else:
                rp.parse(body.splitlines()); note = "robots.txt parsed"
                raw_cd = [float(x) for x in re.findall(r"(?im)^\s*crawl-delay\s*:\s*([\d.]+)", body)]
                if raw_cd:
                    self.raw_cd = getattr(self, "raw_cd", {}); self.raw_cd[host] = max(raw_cd)
        except requests.RequestException as e:
            rp.disallow_all = True; note = f"robots.txt unreachable ({type(e).__name__}) - not fetching"
        cd = None
        try:
            cd = rp.crawl_delay(UA)
        except Exception:
            pass
        cd = max(float(cd or 0), getattr(self, "raw_cd", {}).get(host, 0)) or None
        delay = max(MIN_DELAY, float(cd or 0))
        if cd:
            note += f"; Crawl-delay {cd}"
        self.robots[key] = (rp, delay)
        self.robots_notes[host if scheme == "https" else key] = note
        return self.robots[key]

    def get(self, url, kind="html", params=None):
        try:
            return self._get(url, kind, params)
        except Blocked as e:
            if not self.offline:
                full = url + ("?" + "&".join(f"{k}={quote(str(v))}" for k, v in params.items()) if params else "")
                key = hashlib.sha1(full.encode()).hexdigest()[:16]
                d = os.path.join(RAW, re.sub(r"[^a-z0-9.-]", "_", urlparse(full).netloc.lower()))
                os.makedirs(d, exist_ok=True)
                open(os.path.join(d, key + ".fail"), "w", encoding="utf-8").write(str(e))
            raise

    def save_state(self):
        if self.offline:
            st = json.load(open(f"{RAW}/_state.json"))
            self.robots_notes, self.log = st["robots"], [tuple(x) for x in st["log"]]
        else:
            os.makedirs(RAW, exist_ok=True)
            json.dump(dict(robots=self.robots_notes, log=self.log), open(f"{RAW}/_state.json", "w"))

    def _get(self, url, kind="html", params=None):
        full = url + ("?" + "&".join(f"{k}={quote(str(v))}" for k, v in params.items()) if params else "")
        key = hashlib.sha1(full.encode()).hexdigest()[:16]
        u = urlparse(full)
        path = os.path.join(RAW, re.sub(r"[^a-z0-9.-]", "_", u.netloc.lower()), key)
        if self.offline:
            if os.path.exists(path + ".fail"):
                raise Blocked(open(path + ".fail", encoding="utf-8").read())
            if not os.path.exists(path):
                raise Blocked(f"offline: no cache for {full}")
            return open(path, encoding="utf-8").read()
        with self.locks[u.netloc]:
            rp, delay = self._robots(u.scheme, u.netloc)
            if not rp.can_fetch(UA, full):
                note = self.robots_notes.get(u.netloc if u.scheme == "https" else f"{u.scheme}://{u.netloc}", "")
                if "unreachable" in note or "challenge" in note or "treated as" in note:
                    self._log("robots-unavailable", 0, full)
                    raise Blocked(f"{note} ({full})")
                self._log("robots-disallow", 0, full)
                raise Blocked(f"robots.txt disallows {full}")
            self._wait(u.netloc, delay)
            try:
                r = self.s.get(full, timeout=40)
            except requests.RequestException as e:
                self.last[u.netloc] = time.time()
                self._log(f"error:{type(e).__name__}", 0, full)
                raise Blocked(f"{type(e).__name__} for {full}")
            self.last[u.netloc] = time.time()
        self._log(r.status_code, len(r.content), full)
        if _challenge(r):
            raise Blocked(f"bot challenge at {full} - not bypassing")
        if r.status_code >= 400:
            raise Blocked(f"HTTP {r.status_code} for {full}")
        text = r.content.decode(r.encoding or "utf-8", errors="replace") if kind != "ics" else r.content.decode("utf-8", "replace")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        return text

    def _log(self, status, n, url):
        with self.loglock:
            self.log.append((dt.datetime.now(TZ).isoformat(timespec="seconds"), status, n, url))


def _challenge(r):
    h = {k.lower(): v for k, v in r.headers.items()}
    head = (r.text or "")[:6000].lower()
    return bool(h.get("cf-mitigated") or h.get("sg-captcha") or "sgcaptcha" in head
                or "cf-chl" in head or "challenge-platform" in head
                or ("just a moment" in head and "cloudflare" in head)
                or "captcha" in head and r.status_code in (403, 429, 503))


# ============================================================================ text helpers
def clean(s):
    if s is None:
        return ""
    s = html.unescape(re.sub(r"<[^>]+>", " ", str(s)))
    return re.sub(r"\s+", " ", s).strip()


def html_lines(h):
    """HTML -> list of non-empty text lines (block boundaries become line breaks)."""
    h = re.sub(r"(?is)<(script|style|noscript|svg|head)\b.*?</\1>", " ", h)
    h = re.sub(r"(?is)<!--.*?-->", " ", h)
    h = re.sub(r"(?i)<br\s*/?>|</?(p|div|li|tr|td|th|h[1-6]|section|article|ul|ol|table|header|footer|nav|span class=\"[^\"]*(?:day|time)[^\"]*\")\b[^>]*>", "\n", h)
    t = html.unescape(re.sub(r"<[^>]+>", " ", h))
    return [re.sub(r"[ \t ]+", " ", ln).strip() for ln in t.split("\n") if ln.strip()]


TIME_RE = r"(\d{1,2})(?:[:.](\d{2}))?\s*(a\.?\s?m\.?|p\.?\s?m\.?|am\b|pm\b|noon\b)?"
RANGE_RE = re.compile(TIME_RE + r"\s*(?:-|–|—|to|until)\s*" + TIME_RE, re.I)
ONE_RE = re.compile(TIME_RE, re.I)


def _hm(h, m, mer):
    h, m = int(h), int(m or 0)
    if h > 23 or m > 59:
        return None
    if mer:
        mer = mer.lower()
        if mer.startswith("noon"):
            return (12, m) if h == 12 else None
        pm = mer.startswith("p")
        if h > 12 or h == 0:
            return None
        if pm and h != 12: h += 12
        if not pm and h == 12: h = 0
    return h, m


def parse_times(seg, need_meridiem=True):
    """Return list of (start(h,m), end(h,m)|None) stated in seg, in order."""
    out, used = [], []
    for m in RANGE_RE.finditer(seg):
        h1, m1, mer1, h2, m2, mer2 = m.groups()
        if not mer2 and not mer1 and (need_meridiem or not (m1 and m2)):
            continue
        e = _hm(h2, m2, mer2 or mer1)
        s = _hm(h1, m1, mer1 or mer2)
        if not s or not e:
            continue
        if not mer1 and mer2 and s >= e:   # "11:30 - 1:00 pm" -> 11:30 am
            s2 = _hm(h1, m1, "am")
            s = s2 if s2 and s2 < e else s
        if s >= e:
            continue
        out.append((m.start(), s, e)); used.append((m.start(), m.end()))
    for m in ONE_RE.finditer(seg):
        if any(a <= m.start() < b for a, b in used):
            continue
        h, mi, mer = m.groups()
        if not mer and (need_meridiem or not mi):
            continue
        # skip things like "2nd", years, phone fragments
        before = seg[max(0, m.start() - 1):m.start()]
        if before and (before.isdigit() or before in "-/$#"):
            continue
        s = _hm(h, mi, mer)
        if s:
            out.append((m.start(), s, None))
    out.sort()
    return [(s, e) for _, s, e in out]


def fmt(hm):
    return f"{hm[0]:02d}:{hm[1]:02d}"


def plus(hm, minutes):
    t = hm[0] * 60 + hm[1] + minutes
    t = min(t, 23 * 60 + 59)
    return (t // 60, t % 60)


def find_lang(s):
    for L in LANGS:
        if re.search(r"\b" + re.escape(L) + r"\b", s, re.I):
            return "French" if L == "Français" else L
    return ""


KIND_RULES = [
    ("youth", r"\byouth\b|\bkids?\b|children|child'?s|sunday school|church school|catechism|teen|junior|\bjr\.?\b|awana|pioneer club|cgit|young adult"),
    ("meal", r"\bmeal|supper|lunch|breakfast|brunch|dinner|soup|food bank|food program|pantry|potluck|perogy|perogies|pyrohy|pancake|kitchen"),
    ("study", r"halaqa|bible study|\bstudy\b|\bclass(es)?\b|course|lecture|\btalk\b|seminar|workshop|formation|book club|discussion|lesson|alpha\b|catechesis(?! for)"),
    ("worship", r"worship|\bmass\b|liturg|service|vespers|matins|vigil|eucharist|communion|prayer|rosary|adoration|devotion|divine|holy hour|confession|reconciliation|benediction|praise|celebration|gathering|jumu|jummah|salah|kirtan|satsang|puja|aarti|shabbat|chanting|meditation|sermon|evensong|compline|akathist|moleben|blessing of water|theophany|nativity|christmas|easter|feast"),
    ("community", r"concert|recital|fundraiser|bazaar|sale\b|market|tea\b|coffee|social|fellowship|community|celebration|festival|bingo|games?\b|levee|movie|film|open house|craft"),
]
KIND_RES = [(k, re.compile(p, re.I)) for k, p in KIND_RULES]


STRONG_WORSHIP = re.compile(r"\bmass\b|liturg|worship|\bservices?\b|vespers|matins|eucharist|holy communion|"
                            r"morning prayer|evening prayer|evensong|rosary|adoration|jumu|jummah|kirtan|satsang|shabbat", re.I)


def kind_of(text, default="other"):
    text = re.sub(r"\s+", " ", text)
    if STRONG_WORSHIP.search(re.sub(r"(?i)sunday school|church school", "", text)):
        return "worship"
    for k, rx in KIND_RES:
        if rx.search(text):
            return k
    return default


# ============================================================================ event filtering
DROP_RE = re.compile(
    r"funeral|memorial service|celebration of life|\bwake\b|interment|burial|vigil for the deceased|prayers? for the deceased|"
    r"wedding|marriage|nuptial|baptism|baptis|christening|chrismation|first communion prep|confirmation prep|"
    r"\brental\b|\brent(ed)?\b|booking|booked|\breserved\b|private|staff\b|council|committee|\bboard\b|\bagm\b|annual (general )?meeting|"
    r"\bmeeting\b|\bexec(utive)?\b|rehearsal|practi[cs]e\b|counsel|therapy|\brcia\b|\bocia\b|inquiry|enquiry|conversion|catechumen|"
    r"alcoholics|narcotics|al-anon|\baa\b|\bna\b|12[- ]step|twelve step|support group|grief|bereavement|recovery|addiction|"
    r"blessing of homes|home blessing|house blessing|home visit|hospital visit|clergy day|retreat for clergy|office closed|closed\b|cancel+ed|"
    r"^\s*panakhyda\s*$|parastas|requiem|anniversary of death|repose of|\bin memory of\b|†|\brip\b",
    re.I)
CONCERT_RE = re.compile(r"concert|recital|performance|choir festival|carol (sing|festival)|lessons and carols", re.I)
HONORIFIC = (r"(?:Fr|Father|Rev(?:erend)?|Very Rev|Rt\.? Rev|Most Rev|Msgr|Monsignor|Bishop|Archbishop|Pastor|Deacon|Dn|"
             r"Sister|Sr|Brother|Br|Mother|Elder|Imam|Rabbi|Dr|Mr|Mrs|Ms|Mx|Prof|Professor|Protopresbyter|Archpriest|"
             r"Hieromonk|Abbot|Cantor|Canon|Dean|Ven|Venerable)")
NAME_TOKEN = r"[A-Z][a-zA-Z'’\-]+\.?"


def strip_names(title):
    t = clean(title)
    # Honorific + up to 3 capitalised name tokens (keeps "Archbishop's Levee" which has no following name)
    t = re.sub(r"(?:,?\s*(?:with|by|w/|led by|featuring|feat\.?|presented by|guest speaker:?|speaker:?|celebrant:?|hosted by)\s+)?"
               r"\b" + HONORIFIC + r"\.?\s+(?:" + NAME_TOKEN + r"\s*){1,3}", " ", t)
    # "featuring / with / by Jane Doe" -> drop the named tail
    t = re.sub(r"\s*(?:-|–|:|,)?\s*\b(?:with|by|featuring|feat\.?|presented by|guest speaker|speaker|led by|hosted by)\s+"
               r"(?:" + NAME_TOKEN + r"(?:\s+|$)){1,3}(?=$|[-–:,(])", " ", t)
    t = re.sub(r"\s*(?:for|for the intentions? of|in honou?r of)\s+(?:the late\s+)?(?:" + NAME_TOKEN + r"\s*){2,3}$", "", t)
    t = re.sub(r"\(\s*\)", "", t)
    t = re.sub(r"\s+([,;:])", r"\1", t)
    t = re.sub(r"^[\s\-–—:,|]+|[\s\-–—:,|]+$", "", t)
    return re.sub(r"\s{2,}", " ", t).strip()


def drop_reason(title, desc=""):
    s = f"{title} {desc[:300]}"
    m = DROP_RE.search(title) or (DROP_RE.search(desc[:300]) if re.search(r"private|by invitation|members only|closed to the public", desc[:300], re.I) else None)
    if m:
        w = m.group(0).lower()
        if w.startswith(("rehears", "practi")) and CONCERT_RE.search(title):
            return None
        return f"excluded:{w.strip()}"
    if re.search(r"by invitation|members only|closed to the public|invitation only", s, re.I):
        return "excluded:private"
    return None


HOME_RE = re.compile(r"\b(home of|residence|'s home|’s home|'s house|’s house|private home|house church|zoom|online|virtual|livestream only)\b", re.I)


# ============================================================================ congregations + matching
DENOM_WORDS = {
    "catholic": ["catholic", "roman", "rc", "parish", "paroisse", "mass"],
    "ukrainian catholic": ["ukrainian catholic", "eparchy", "ukrainian"],
    "anglican": ["anglican"],
    "orthodox": ["orthodox", "romanian", "greek", "serbian", "coptic", "ukrainian orthodox", "russian", "bukowinian"],
    "united": ["united church", "united"],
    "lutheran": ["lutheran", "elcic"],
    "mennonite": ["mennonite"],
}
DENOM_CONFLICT = {"catholic": ["anglican", "lutheran", "united", "orthodox", "baptist", "ukrainian catholic", "mennonite", "presbyterian"],
                  "ukrainian catholic": ["orthodox", "anglican", "lutheran", "united"],
                  "anglican": ["roman catholic", "lutheran", "united", "orthodox", "baptist"],
                  "orthodox": ["roman catholic", "anglican", "lutheran", "united", "ukrainian catholic"],
                  "united": ["roman catholic", "anglican", "lutheran", "orthodox"],
                  "lutheran": ["roman catholic", "anglican", "united", "orthodox"],
                  "mennonite": ["roman catholic", "anglican", "united", "orthodox"]}
STOP = {"the", "of", "in", "inc", "incorporated", "corp", "corporation", "regina", "saskatchewan", "sask", "sk", "church",
        "parish", "roman", "catholic", "rc", "r", "c", "la", "le", "paroisse", "de", "du", "des", "congregation", "and",
        "a", "an", "anglican", "lutheran", "united", "orthodox", "romanian", "greek", "serbian", "ukrainian", "evangelical",
        "polish", "canada", "community", "an", "association", "christian", "faithful", "cathedral", "co", "chapel", "at",
        "for", "on", "saskatchewan", "mennonite", "brethren"}


def norm_tokens(name):
    s = clean(name).lower().replace("&", " and ").replace("’", "'")
    s = re.sub(r"\bsaint\b|\bste?\b\.?|\bst-", "st ", s)
    s = re.sub(r"'s\b", "", s)
    s = re.sub(r"[^a-z0-9]+", " ", s)
    s = re.sub(r"\bst\s+", "st_", s)     # bind "st" to the saint's name
    return {t for t in s.split() if t not in STOP}


def load_congregations():
    rows = list(csv.DictReader(open(CONG, encoding="utf-8")))
    for r in rows:
        r["_tok"] = norm_tokens(r["name"]) | norm_tokens(r.get("place_name", ""))
        r["_ntok"] = norm_tokens(r["name"])
        r["_text"] = f"{r['name']} {r.get('denomination_hint', '')} {r.get('place_name', '')}".lower()
        pm = r.get("place_method", "")
        r["_located"] = bool(r.get("lon")) and not pm.startswith(("none", "off-map", "mailing", "web-home", "web-office"))
    return rows


# Explicit, reviewed aliases (source name -> bn) where token matching cannot work.
ALIASES = {
    ("archregina", "rcmp chapel depot division, regina, saskatchewan"): "887604460RR0001",
    ("archregina", "regina latin mass community (an association of the christian faithful)"): "783956949RR0001",
    ("archregina", "st. anthony (polish)"): "119111219RR0001",
    ("archregina", "st. martin de porres"): "119111433RR0001",
    ("archregina", "campion college chapel"): "119220549RR0001",
    ("archregina", "paroisse saint-jean-baptiste"): "107813503RR0001",
    ("skeparchy", "cat19"): "119168383RR0001",   # category "Regina St. Athanasius & Moose Jaw District"
    ("skeparchy", "cat20"): "890163249RR0001",   # category "Regina St. Basil & Montmartre District"
    ("gracemennonite", "grace mennonite church"): "107445017RR0001",
    ("knoxmet", "knox-metropolitan united church"): "107574998RR0001",
}


class Matcher:
    def __init__(self, rows):
        self.rows = rows
        self.by_bn = {r["bn"]: r for r in rows}
        self.records = []      # (source, source_name, bn, name, method, confidence, score, candidates)
        self.cache = {}

    def match(self, source, name, denom=None):
        key = (source, name.strip().lower())
        if key in self.cache:
            return self.cache[key]
        res = self._match(source, name, denom)
        self.cache[key] = res
        bn, method, conf, score, cands = res
        self.records.append(dict(source=source, source_name=name, bn=bn or "",
                                 congregation_name=self.by_bn[bn]["name"] if bn else "",
                                 method=method, confidence=conf, score=round(score, 2), candidates=cands))
        return res

    def _match(self, source, name, denom):
        k = (source, name.strip().lower())
        if k in ALIASES:
            return ALIASES[k], "alias (reviewed)", "high", 1.0, ""
        st = norm_tokens(name)
        if not st:
            return None, "no distinctive tokens", "none", 0, ""
        scored = []
        for r in self.rows:
            ct = r["_ntok"]
            if not ct:
                continue
            j = len(st & ct) / len(st | ct)
            jp = len(st & r["_tok"]) / len(st | r["_tok"]) if r["_tok"] else 0
            sc = max(j, jp * 0.9)
            # a bare saint token must match exactly (st_mary vs st_martin are different)
            if any(t.startswith("st_") for t in st) and not (st & ct & {t for t in st if t.startswith("st_")}):
                sc *= 0.3
            if denom:
                txt = r["_text"]
                if any(w in txt for w in DENOM_WORDS.get(denom, [])):
                    sc += 0.15
                if any(w in txt for w in DENOM_CONFLICT.get(denom, [])):
                    sc -= 0.6
            if r.get("halo_basis") != "faith" and source != "archregina":
                sc -= 0.2
            scored.append((sc, r["bn"]))
        scored.sort(reverse=True)
        cands = "; ".join(f"{self.by_bn[b]['name'][:50]} ({s:.2f})" for s, b in scored[:3])
        if not scored or scored[0][0] < 0.6:
            return None, "token match below threshold", "none", scored[0][0] if scored else 0, cands
        if len(scored) > 1 and scored[0][0] - scored[1][0] < 0.1:
            return None, "ambiguous token match", "none", scored[0][0], cands
        s, bn = scored[0]
        conf = "high" if s >= 0.95 else "medium" if s >= 0.75 else "low"
        return bn, "token match", conf, s, cands


# ============================================================================ outputs (accumulators)
class Out:
    def __init__(self, matcher):
        self.m = matcher
        self.weekly, self.events, self.unmatched = [], [], []
        self.sources = {}         # source -> dict(status, notes, n_weekly, n_events)
        self.dropped = Counter()
        self.lock = Lock()
        self.now = dt.datetime.now(TZ)

    def src(self, name, **kw):
        with self.lock:
            d = self.sources.setdefault(name, dict(status="ok", notes=[], weekly=0, events=0, urls=set()))
            for k, v in kw.items():
                if k == "note":
                    d["notes"].append(v)
                elif k == "url":
                    d["urls"].add(v)
                else:
                    d[k] = v

    def add_weekly(self, source, src_name, bn, mconf, day, start, end, kind, lang, url, note="", denom=None):
        with self.lock:
            if not bn:
                self.unmatched.append(dict(source=source, source_name=src_name, item="weekly",
                                           detail=f"{DAYS[day]} {fmt(start)} {kind} {lang}".strip(), source_url=url,
                                           candidates=self._cands(source, src_name)))
                return
            e_est = "N" if end else "Y"
            end = end or plus(start, DEFAULT_MIN)
            self.weekly.append(dict(bn=bn, congregation_name=self.m.by_bn[bn]["name"], day=day, start=fmt(start),
                                    end=fmt(end), end_estimated=e_est, kind=kind, language=lang, source_url=url,
                                    fetched_at=self.now.isoformat(timespec="seconds"), basis="scheduled",
                                    source=source, match_confidence=mconf, notes=note[:160]))
            self.sources[source]["weekly"] += 1

    def add_event(self, source, src_name, bn, mconf, title, desc, start, end, url, location, all_day=False):
        title_clean = strip_names(title)
        r = drop_reason(title, desc)
        with self.lock:
            if r:
                self.dropped[(source, r)] += 1
                return
            if not location or HOME_RE.search(location):
                self.dropped[(source, "excluded:no or private/online location")] += 1
                return
            if all_day:
                self.dropped[(source, "excluded:all-day/no stated time")] += 1
                return
            if not bn:
                self.unmatched.append(dict(source=source, source_name=src_name, item="event",
                                           detail=f"{start.isoformat()} {title_clean}", source_url=url,
                                           candidates=self._cands(source, src_name)))
                return
            e_est = end is None or end <= start
            if e_est:
                end = start + dt.timedelta(minutes=DEFAULT_MIN)
            eid = hashlib.sha1(f"{source}|{bn}|{start.isoformat()}|{title_clean.lower()}".encode()).hexdigest()[:16]
            if any(e["id"] == eid for e in self.events):
                return
            self.events.append(dict(id=eid, bn=bn, congregation_name=self.m.by_bn[bn]["name"], title=title_clean,
                                    kind=kind_of(title + " " + desc[:200]), start=start.isoformat(timespec="minutes"),
                                    end=end.isoformat(timespec="minutes"), end_estimated="Y" if e_est else "N",
                                    location=location, source_url=url, source=source, match_confidence=mconf,
                                    basis="scheduled"))
            self.sources[source]["events"] += 1

    def _cands(self, source, name):
        for rec in self.m.records:
            if rec["source"] == source and rec["source_name"] == name:
                return rec["candidates"]
        return ""


# ============================================================================ generic weekly-time text parser
SEASONAL = re.compile(r"christmas|easter|good friday|holy (thursday|saturday|week)|ash wednesday|palm sunday|new year|"
                      r"thanksgiving|pentecost sunday|advent|lent(en)?\b|remembrance|canada day|summer (hours|schedule)|"
                      r"\b(jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?[\s|]{1,5}\d{1,2}(st|nd|rd|th)?\b|\d{1,2}/\d{1,2}|"
                      r"\bin (the )?(summer|winter|spring|fall)\b|\bgood\b\W*$", re.I)
PAUSED = re.compile(r"on (a )?break|on hiatus|suspended|paused|cancel+ed|not meeting|resum(e|ing)", re.I)
NOT_WEEKLY = re.compile(r"\b(first|second|third|fourth|fifth|last|1st|2nd|3rd|4th|5th|every other|alternate|bi-?weekly|"
                        r"monthly|each month|of the month|of each month|occasional|selected|some)\b", re.I)
OFFICE = re.compile(r"office|hours of operation|open(ing)? hours|\bopen\b|closed|reception|admin|by appointment|"
                    r"deadline|registration|register|rental|thrift|store|shop|phone|call\b|tel\b|fax|email", re.I)
ACTIVITY = re.compile(KIND_RULES[3][1] + "|" + KIND_RULES[0][1] + "|" + KIND_RULES[2][1] + "|" + KIND_RULES[1][1], re.I)
DAY_RE = re.compile(r"\b(sun|mon|tues|tue|wednes|wed|thurs|thu|fri|satur|sat)(?:day)?s?\b\.?", re.I)
DAY_FULL_RE = re.compile(r"\b(sunday|monday|tuesday|wednesday|thursday|friday|saturday)s?\b", re.I)


def _day_index(tok):
    t = tok.lower()
    for i, d in enumerate(DAYS):
        if d.startswith(t[:3]):
            return i
    return None


def text_slots(text, require_activity=True, need_meridiem=True):
    """Find '<Day> ... <time>[ - <time>]' statements in flowing text. Returns list of dicts."""
    out = []
    flat = re.sub(r"\s*\n\s*", " | ", text)
    for m in DAY_FULL_RE.finditer(flat):
        day = DAY_IDX[m.group(1).lower()]
        if re.search(r"(?i)\d\s*(a\.?m\.?|p\.?m\.?)\s*(,|on|every)?\s*$", flat[max(0, m.start() - 14):m.start()]):
            continue                   # "<time> <Day>" form - handled by the time-before-day pass
        seg = flat[m.end():m.end() + 70]
        # stop at a different weekday or a sentence end
        stop = len(seg)
        for m2 in DAY_FULL_RE.finditer(seg):
            if DAY_IDX[m2.group(1).lower()] != day:
                # "Sunday & Wednesday 7 pm" style lists are ambiguous -> stop
                stop = min(stop, m2.start()); break
        dot = re.search(r"(?<![ap])(?<![ap]\.m)\.(\s|$)|;|\|\s*\|", seg)
        if dot:
            stop = min(stop, dot.start())
        seg = seg[:stop]
        between_lim = re.search(r"\d", seg)
        if not between_lim:
            continue
        between = seg[:between_lim.start()]
        if len(between) > 45 or SEASONAL.search(between) or NOT_WEEKLY.search(between):
            continue
        before = flat[max(0, m.start() - 70):m.start()]
        if NOT_WEEKLY.search(before[-30:]) or SEASONAL.search(before[-25:]):
            continue
        # after the first stated time, only follow a plain list ("8:30 am, 10:00 am & 11:30 am"):
        # the first real word ends the statement, so a later label's time is never attached to this day
        cands_ = [x for x in (RANGE_RE.search(seg, between_lim.start()), ONE_RE.search(seg, between_lim.start())) if x]
        fm = min(cands_, key=lambda x: (x.start(), -x.end())) if cands_ else None
        if fm:
            pos = fm.end()
            while True:
                cm = re.match(r"(?i)\s*[a-z' ]{0,25}?\s*(,|&|\band\b)\s*(?=\d)", seg[pos:])
                nm = cm and (RANGE_RE.match(seg, pos + cm.end()) or ONE_RE.match(seg, pos + cm.end()))
                if not cm or not nm or DAY_FULL_RE.search(cm.group(0)) or OFFICE.search(cm.group(0)):
                    break
                pos = nm.end()
            fm = type("F", (), {"end": lambda self, p=pos: p})()
            wm = re.search(r"(?i)\b(?!(?:am|pm|a\.m|p\.m|and|noon)\b)[a-z]{2,}", seg[fm.end():])
            if wm:
                stop2 = fm.end() + wm.start()
                rest = seg[stop2:]
                seg = seg[:stop2]
            else:
                rest = ""
        else:
            rest = ""
        times = parse_times(seg, need_meridiem=need_meridiem)
        if not times:
            continue
        if need_meridiem and any(e and (e[0] * 60 + e[1]) - (s_[0] * 60 + s_[1]) > 180 for s_, e in times):
            continue                    # > 3 h "service" is almost always office/opening hours
        after = (rest + " " + flat[m.end() + stop:m.end() + stop + 60])[:80]
        ctx_label = f"{between} {seg} {after[:50]}"
        ctx = f"{before} {m.group(0)} {seg} {after}"
        if SEASONAL.search(seg) or NOT_WEEKLY.search(seg) or SEASONAL.search(after[:35]) or SEASONAL.search(before[-40:]):
            continue
        if OFFICE.search(f"{before[-70:]} {between}") or PAUSED.search(after[:80]):
            continue
        if require_activity and not ACTIVITY.search(f"{before[-50:]} {m.group(0)}{ctx_label}"):
            continue
        # kind from the words between the day and the time ("Sunday School : 10 am"), else nearby text
        lab = f"{m.group(0)} {between}"
        tail = seg[between_lim.start():][:45]
        kind = (kind_of(lab, default="") if re.search(r"[a-z]{3}", between, re.I) else "") or \
            (lambda k: "" if k == "community" else k)(kind_of(after[:45], default="")) or \
            (lambda k: "worship" if k == "community" else k)(kind_of(before[-50:], default="worship"))
        lang = find_lang(ctx_label)
        for s, e in times[:4]:
            out.append(dict(day=day, start=s, end=e, kind=kind, lang=lang, evidence=clean(f"{m.group(0)} {seg}")[:150]))
    # time-before-day: "10:30 AM Sunday Worship" / "Worship at 10:30 am on Sundays"
    for m in re.finditer(TIME_RE + r"\s*(?:\(|,|on|every|each)?\s*(sunday|monday|tuesday|wednesday|thursday|friday|saturday)s?\b",
                         flat, re.I):
        h, mi, mer, dname = m.groups()
        if not mer:
            continue
        s = _hm(h, mi, mer)
        if not s:
            continue
        ctx = flat[max(0, m.start() - 60):m.end() + 50]
        if SEASONAL.search(ctx[40:]) or NOT_WEEKLY.search(ctx) or OFFICE.search(ctx) or PAUSED.search(ctx):
            continue
        if require_activity and not ACTIVITY.search(ctx):
            continue
        day = DAY_IDX[dname.lower()]
        if any(o["day"] == day and o["start"] == s for o in out):
            continue
        out.append(dict(day=day, start=s, end=None, kind=kind_of(flat[max(0, m.start() - 60):m.start()], "") or kind_of(ctx, "worship"),
                        lang=find_lang(ctx),
                        evidence=clean(ctx)[:150]))
    return out


# ============================================================================ SOURCES
def src_archregina(P, O, M):
    S = "archregina"
    O.src(S, url="https://archregina.sk.ca/parishes/")
    try:
        idx = P.get("https://archregina.sk.ca/parishes/")
    except Blocked as e:
        O.src(S, status="failed", note=str(e)); return
    parishes = re.findall(r'href="(https://archregina\.sk\.ca/parish/[^"]+)">([^<]*)</a>\s*<strong>\(Regina\)</strong>', idx)
    parishes = list(dict.fromkeys(parishes))
    O.src(S, note=f"{len(parishes)} parishes listed with (Regina) on the index")
    for url, name in parishes:
        name = html.unescape(name).strip()
        try:
            h = P.get(url)
        except Blocked as e:
            O.src(S, note=f"{name}: {e}"); continue
        bn, meth, conf, _, _ = M.match(S, name, "catholic")
        # Mass Times tab pane: first awb-tab-pane-inner after the "Mass Times" heading
        i = h.find(">Mass Times</h4>")
        pane_start = h.find("awb-tab-pane-inner", i)
        pane_end = h.find("awb-tab-pane-inner", pane_start + 30)
        if i < 0 or pane_start < 0:
            O.src(S, note=f"{name}: no Mass Times block"); continue
        lines = html_lines(h[pane_start:pane_end if pane_end > 0 else pane_start + 20000])
        lines = [l for l in lines if not l.startswith(("Reconciliation", "Mass Times")) and "<" not in l and '="' not in l]
        cur, n0 = None, O.sources[S]["weekly"]
        j = 0
        while j < len(lines):
            ln = lines[j]
            d = ln.lower().rstrip(":")
            if d in DAY_IDX:
                cur = DAY_IDX[d]; j += 1; continue
            t = parse_times(ln, need_meridiem=True)
            if cur is not None and t:
                notes = []
                k = j + 1
                while k < len(lines) and lines[k].lower().rstrip(":") not in DAY_IDX and not parse_times(lines[k]):
                    notes.append(lines[k]); k += 1
                nt = " ".join(notes)
                if not NOT_WEEKLY.search(nt + " " + ln):
                    for s, e in t:
                        O.add_weekly(S, name, bn, conf, cur, s, e, "worship",
                                     find_lang(nt) or ("Latin" if "latin mass" in name.lower() else ""), url,
                                     note=("Mass; " + nt).strip("; "), denom="catholic")
                j = k; continue
            j += 1
        if O.sources[S]["weekly"] == n0:
            O.src(S, note=f"{name}: Mass Times block present but no day+time parsed")
    # Archdiocesan events calendar (Tribe REST) - keep events with a Regina venue
    S2 = "archregina-events"
    O.src(S2, url="https://archregina.sk.ca/wp-json/tribe/events/v1/events")
    tribe_events(P, O, M, S2, "https://archregina.sk.ca", denom="catholic", venue_match=True)


def window():
    now = dt.datetime.now(TZ)
    return now, now + dt.timedelta(days=WINDOW_DAYS)


def tribe_events(P, O, M, S, base, categories=None, denom=None, venue_match=False, fixed_bn=None,
                 keep_venue=None, cat_bn=None):
    """The Events Calendar REST. Returns number of raw events seen, or None if unavailable."""
    a, b = window()
    url = f"{base}/wp-json/tribe/events/v1/events"
    params = dict(per_page=50, start_date=a.strftime("%Y-%m-%d"), end_date=b.strftime("%Y-%m-%d"))
    if categories:
        params["categories"] = ",".join(map(str, categories))
    seen, page = 0, 1
    while page <= 10:
        params["page"] = page
        try:
            d = json.loads(P.get(url, kind="json", params=params))
        except Blocked as e:
            O.src(S, status="failed" if page == 1 else O.sources[S]["status"], note=str(e)); return None
        except ValueError:
            O.src(S, status="failed", note="Tribe REST returned non-JSON"); return None
        evs = d.get("events", [])
        for e in evs:
            seen += 1
            title = clean(e.get("title"))
            desc = clean(e.get("description"))
            v = e.get("venue") or {}
            if isinstance(v, list):
                v = v[0] if v else {}
            vname, vcity, vaddr = clean(v.get("venue")), clean(v.get("city")), clean(v.get("address"))
            tz = ZoneInfo(e.get("timezone") or "America/Regina") if (e.get("timezone") or "").count("/") else TZ
            try:
                st = dt.datetime.fromisoformat(e["start_date"]).replace(tzinfo=tz).astimezone(TZ)
                en = dt.datetime.fromisoformat(e["end_date"]).replace(tzinfo=tz).astimezone(TZ)
            except Exception:
                continue
            all_day = bool(e.get("all_day")) or (st.hour == 0 and st.minute == 0 and en.hour == 0 and en.minute == 0)
            location, bn, conf, sname = None, fixed_bn, "high", vname or title
            cats = {c.get("id") for c in e.get("categories", [])}
            if keep_venue:
                location, bn, conf, sname = keep_venue(title, vname, vcity, vaddr, cats)
                title = re.sub(r"^\s*Regina\s*[–—-]\s*", "", title)
            elif vname or vaddr:
                if vcity and vcity.lower() != "regina":
                    O.dropped[(S, f"excluded:venue outside Regina ({vcity})")] += 1; continue
                location = ", ".join(x for x in (vname, vaddr, vcity) if x)
                if venue_match and not fixed_bn:
                    bn, _, conf, _, _ = M.match(S, vname or vaddr, denom)
            O.add_event(S, sname, bn, conf, title, desc, st, en, e.get("url") or base, location, all_day=all_day)
        if not d.get("next_rest_url") or not evs:
            break
        page += 1
    O.src(S, note=f"{seen} raw events in window")
    return seen


def src_skeparchy(P, O, M):
    S = "skeparchy"
    O.src(S, url="https://skeparchy.org/wp-json/tribe/events/v1/events")
    try:
        cats = json.loads(P.get("https://skeparchy.org/wp-json/tribe/events/v1/categories", kind="json",
                                params=dict(per_page=100)))["categories"]
    except (Blocked, ValueError, KeyError) as e:
        O.src(S, status="failed", note=f"categories: {e}"); return
    want = {}
    for c in cats:
        nm = clean(c["name"]).lower()
        if "regina" in nm and "athanasius" in nm:
            want[c["id"]] = ALIASES[("skeparchy", "cat19")]
        elif "regina" in nm and "basil" in nm:
            want[c["id"]] = ALIASES[("skeparchy", "cat20")]
    O.src(S, note="categories used: " + ", ".join(f"{k}->{M.by_bn[v]['name'][:40]}" for k, v in want.items()))
    for bn in want.values():
        M.records.append(dict(source=S, source_name=f"Tribe category for {M.by_bn[bn]['name'][:40]}", bn=bn,
                              congregation_name=M.by_bn[bn]["name"], method="category->parish (reviewed alias)",
                              confidence="high", score=1.0, candidates=""))

    def keep(title, vname, vcity, vaddr, cats):
        hit = [want[c] for c in cats if c in want]
        if vname or vcity:
            if vcity and vcity.lower() != "regina" and "regina" not in vname.lower():
                return None, None, "none", vname
            loc = ", ".join(x for x in (vname, vaddr, vcity) if x)
            if "basil" in vname.lower():
                return loc, want_bn("basil"), "high", vname
            if "athanasius" in vname.lower():
                return loc, want_bn("athanasius"), "high", vname
            return (loc, hit[0], "medium", vname) if len(hit) == 1 else (None, None, "none", vname)
        # No venue in feed: the eparchy titles every parish service "<Town> – <service>". Keep only
        # "Regina – ..." entries in exactly one Regina parish category -> that parish's own church.
        if re.match(r"^\s*Regina\s*[–—-]", title) and len(set(hit)) == 1:
            return f"{M.by_bn[hit[0]]['name']} (parish church; feed category + 'Regina –' title)", hit[0], "high", title
        return None, None, "none", title

    def want_bn(word):
        for v in want.values():
            if word in M.by_bn[v]["name"].lower() or word in M.by_bn[v]["place_name"].lower():
                return v
        return None

    tribe_events(P, O, M, S, "https://skeparchy.org", categories=list(want), keep_venue=keep)


def ics_feed(P, O, M, S, url, bn, location, keep_all_location=True):
    a, b = window()
    O.src(S, url=url)
    try:
        txt = P.get(url, kind="ics")
    except Blocked as e:
        O.src(S, status="failed", note=str(e)); return
    try:
        cal = icalendar.Calendar.from_ical(txt)
        occ = recurring_ical_events.of(cal).between(a, b)
    except Exception as e:
        O.src(S, status="failed", note=f"ICS parse error {e}"); return
    n = 0
    for ev in occ:
        n += 1
        title = clean(ev.get("SUMMARY"))
        desc = clean(ev.get("DESCRIPTION"))
        loc = clean(ev.get("LOCATION"))
        s, e = ev.get("DTSTART").dt, ev.get("DTEND").dt if ev.get("DTEND") else None
        all_day = not isinstance(s, dt.datetime)
        if all_day:
            s = dt.datetime(s.year, s.month, s.day, tzinfo=TZ)
        s = s if s.tzinfo else s.replace(tzinfo=TZ)
        e = (e if isinstance(e, dt.datetime) else None)
        e = (e if (e is None or e.tzinfo) else e.replace(tzinfo=TZ))
        if loc and not re.search(location["match"], loc, re.I):
            O.dropped[(S, "excluded:location not the congregation's building")] += 1; continue
        O.add_event(S, M.by_bn[bn]["name"], bn, "high", title, desc, s.astimezone(TZ), e.astimezone(TZ) if e else None,
                    url, loc or location["default"], all_day=all_day)
    O.src(S, note=f"{n} occurrences in window")


def src_google_ics(P, O, M):
    # Both feeds are configured, but calendar.google.com/robots.txt is "Allow: /$  Disallow: /";
    # the Polite fetcher therefore refuses them. Left in so a future robots change is picked up.
    ics_feed(P, O, M, "st-cecilia-gcal",
             "https://calendar.google.com/calendar/ical/nj42vu1q54h88ds3e656fjaj94%40group.calendar.google.com/public/basic.ics",
             "107910754RR0001",
             dict(match=r"cecilia|2240 ?massey|massey", default="St. Cecilia Church"))
    ics_feed(P, O, M, "grace-mennonite-gcal",
             "https://calendar.google.com/calendar/ical/admin%40gracemennoniteregina.com/public/basic.ics",
             "107445017RR0001", dict(match=r"grace|2935 pasqua|pasqua", default="Grace Mennonite Church, 2935 Pasqua St"))


def src_gocregina(P, O, M):
    S = "gocregina"
    O.src(S, url="https://gocregina.com/wp-json/tribe/events/v1/events")
    bn = "108036518RR0001"
    M.records.append(dict(source=S, source_name="St. Paul's Greek Orthodox (gocregina.com)", bn=bn,
                          congregation_name=M.by_bn[bn]["name"], method="site owner (reviewed alias)",
                          confidence="high", score=1.0, candidates=""))

    def keep(title, vname, vcity, vaddr, cats):
        if (vcity and vcity.lower() == "regina") or "regina" in vname.lower():
            return ", ".join(x for x in (vname, vaddr, vcity) if x), bn, "high", vname
        return None, None, "none", vname
    tribe_events(P, O, M, S, "https://gocregina.com", keep_venue=keep)


def src_knoxmet(P, O, M):
    S = "knoxmet"
    bn = ALIASES[("knoxmet", "knox-metropolitan united church")]
    M.records.append(dict(source=S, source_name="Knox-Metropolitan United Church (knoxmetregina.org)", bn=bn,
                          congregation_name=M.by_bn[bn]["name"], method="site owner (reviewed alias)",
                          confidence="high", score=1.0, candidates=""))
    O.src(S, url="https://knoxmetregina.org/wp-json/tribe/events/v1/events")

    def keep(title, vname, vcity, vaddr, cats):
        if vname and re.search(r"knox", vname, re.I) or (vaddr and re.search(r"2340 victoria", vaddr, re.I)):
            return ", ".join(x for x in (vname, vaddr, vcity) if x), bn, "high", vname
        if vname and vcity.lower() == "regina" and not HOME_RE.search(vname):
            return ", ".join(x for x in (vname, vaddr, vcity) if x), bn, "high", vname
        return None, None, "none", vname or title
    tribe_events(P, O, M, S, "https://knoxmetregina.org", keep_venue=keep)
    page_weekly(P, O, M, S, "https://knoxmetregina.org/", bn, "high")


def page_weekly(P, O, M, S, url, bn, conf, require_activity=True, src_name=None):
    O.src(S, url=url)
    try:
        h = P.get(url)
    except Blocked as e:
        O.src(S, note=str(e)); return None
    lines = html_lines(h)
    slots = dedupe_slots(text_slots("\n".join(lines), require_activity=require_activity))
    for sl in slots:
        O.add_weekly(S, src_name or (M.by_bn[bn]["name"] if bn else url), bn, conf, sl["day"], sl["start"], sl["end"],
                     sl["kind"], sl["lang"], url, note=sl["evidence"])
    return h


def dedupe_slots(slots):
    seen, out = set(), []
    for s in slots:
        k = (s["day"], s["start"], s["kind"])
        if k in seen:
            continue
        seen.add(k); out.append(s)
    return out


def src_gracemennonite(P, O, M):
    S = "gracemennonite"
    bn = ALIASES[("gracemennonite", "grace mennonite church")]
    M.records.append(dict(source=S, source_name="Grace Mennonite Church (gracemennoniteregina.ca)", bn=bn,
                          congregation_name=M.by_bn[bn]["name"], method="site owner (reviewed alias)",
                          confidence="high", score=1.0, candidates=""))
    page_weekly(P, O, M, S, "https://gracemennoniteregina.ca/worship", bn, "high")


def src_anglican(P, O, M):
    S = "anglican-quappelle"
    base = "https://www.quappelle.anglican.ca"
    O.src(S, url=f"{base}/sitemap.xml")
    try:
        sm = P.get(f"{base}/sitemap.xml")
    except Blocked as e:
        O.src(S, status="failed", note=str(e)); return
    urls = sorted(set(u for u in re.findall(r"<loc>([^<]+/churches/[^<]+)</loc>", sm)))
    regina = 0
    for u in urls:
        try:
            h = P.get(u)
        except Blocked as e:
            O.src(S, note=f"{u}: {e}"); continue
        lines = html_lines(h)
        txt = "\n".join(lines)
        addr_i = next((i for i, l in enumerate(lines) if re.search(r",\s*SK\b", l) and "1501 College" not in l), None)
        if addr_i is None or not re.search(r"\bRegina\b", lines[addr_i]):
            continue
        tm = re.search(r"<title>([^<|]+)", h)
        name = clean(tm.group(1)) if tm else u.rsplit("/", 1)[-1]
        name = re.sub(r"\s*[-–|].*$", "", name)
        if "synod office" in name.lower():
            continue
        regina += 1
        # the church's own block: the ~25 lines above its "Regina, SK" address line
        block = lines[max(0, addr_i - 25):addr_i + 1]
        btxt = "\n".join(block)
        bn, meth, conf, _, _ = M.match(S, name, "anglican")
        slots = dedupe_slots(text_slots(btxt, require_activity=False))
        if not slots:
            O.src(S, note=f"{name}: page has no parsable weekly time")
        for sl in slots:
            O.add_weekly(S, name, bn, conf, sl["day"], sl["start"], sl["end"], sl["kind"], sl["lang"], u,
                         note=sl["evidence"], denom="anglican")
    O.src(S, note=f"{len(urls)} church pages in sitemap, {regina} with a Regina address")


OCA_PARISHES = ["oca-ro-regsgc", "oca-ro-regsnc"]   # St. George Cathedral, St. Nicholas (Romanian Episcopate)


def src_oca(P, O, M):
    S = "oca"
    for slug in OCA_PARISHES:
        u = f"https://www.oca.org/parishes/{slug}"
        O.src(S, url=u)
        try:
            h = P.get(u)
        except Blocked as e:
            O.src(S, status="failed", note=str(e)); continue
        tm = re.search(r"<h1[^>]*>(.*?)</h1>", h, re.S)
        name = clean(tm.group(1)) if tm else slug
        name = re.sub(r"\s*Regina.*$", "", name).strip()
        bn, meth, conf, _, _ = M.match(S, name, "orthodox")
        i = h.find("Schedule of Services")
        j = h.find("<h2", i + 10)
        if i < 0:
            O.src(S, note=f"{name}: no schedule"); continue
        block = h[i:j if j > 0 else i + 5000]
        lang_all = find_lang(clean(re.search(r"(?s)<p>(.*?)</p>", block).group(1))) if "<p>" in block else ""
        for p in re.findall(r"(?s)<p>(.*?)</p>", block):
            parts = re.split(r"(?i)<br\s*/?>", p)
            if len(parts) < 2:
                continue
            what, when = clean(parts[0]), clean(" ".join(parts[1:]))
            dm = DAY_FULL_RE.search(when)
            if not dm or re.search(r"feast|holy day|great", when, re.I):
                continue
            day = DAY_IDX[dm.group(1).lower()]
            # "8:30 AM Matins, 9:30 AM Divine Liturgy followed by Church School."
            for m in re.finditer(TIME_RE + r"\s+([^,;]+)", what, re.I):
                s = _hm(m.group(1), m.group(2), m.group(3))
                if not s or not m.group(3):
                    continue
                label = m.group(4)
                O.add_weekly(S, name, bn, conf, day, s, None, kind_of(label, "worship"),
                             find_lang(label) or lang_all, u, note=clean(f"{when}: {label}"), denom="orthodox")


def src_sasksynod(P, O, M):
    S = "elcic-sasksynod"
    u = "https://www.sasksynod.ca/"
    O.src(S, url=u)
    try:
        h = P.get(u)
    except Blocked as e:
        O.src(S, status="failed", note=str(e) + " (server refuses this honest User-Agent; not retried with another)")
        return
    links = sorted(set(re.findall(r'href="([^"]*church-profile-page/\d+)"', h)))
    for l in links:
        l = urljoin(u, l)
        try:
            ph = P.get(l)
        except Blocked as e:
            O.src(S, note=str(e)); continue
        lines = html_lines(ph)
        if not re.search(r"\bRegina\b", "\n".join(lines)):
            continue
        tm = re.search(r"<h1[^>]*>(.*?)</h1>", ph, re.S)
        name = clean(tm.group(1)) if tm else l
        bn, meth, conf, _, _ = M.match(S, name, "lutheran")
        for sl in dedupe_slots(text_slots("\n".join(lines), require_activity=False)):
            O.add_weekly(S, name, bn, conf, sl["day"], sl["start"], sl["end"], sl["kind"], sl["lang"], l,
                         note=sl["evidence"], denom="lutheran")


# ---------------------------------------------------------------------------- congregation websites (CRA)
SKIP_HOSTS = re.compile(r"facebook|instagram|twitter|youtube|linktr|wix(site)?\.com$|google|archregina|skeparchy|"
                        r"gocregina|knoxmetregina|gracemennonite|quappelle|oca\.org|sasksynod|elcic|united-church|"
                        r"unitedchurch|anglican\.ca|salvationarmy|jw\.org|yfc|ymca|ywca|cfsregina|canadahelps", re.I)
LINK_KW = re.compile(r"worship|service|times|visit|new here|i'?m new|plan a visit|sunday|mass|liturg|schedule|"
                     r"gather|join us|about|connect|ministr|youth|kids|events?|calendar|prayer|program", re.I)


def site_candidates(rows):
    by_bn = {r["bn"]: r for r in rows}
    latest = {}
    for r in csv.DictReader(open(WEBURL, encoding="utf-8", errors="replace")):
        if r["BN"] in by_bn:
            y = r["ds_year"]
            if r["BN"] not in latest or y >= latest[r["BN"]][0]:
                latest[r["BN"]] = (y, r["url"].strip())
    hosts = defaultdict(list)
    for bn, (y, u) in latest.items():
        u = u.lower().strip().rstrip("/")
        if not u or "@" in u:
            continue
        u = re.sub(r"^https?://", "", u)
        host = u.split("/")[0]
        hosts[host].append((bn, u))
    out = []
    for host, lst in hosts.items():
        if len({b for b, _ in lst}) > 1 or SKIP_HOSTS.search(host):
            continue                        # shared domains are ambiguous; covered or social hosts skipped
        bn, u = lst[0]
        r = by_bn[bn]
        if r.get("religious") != "Y" or r.get("halo_basis") != "faith" or not r["_located"]:
            continue
        out.append((bn, host, "https://" + u + ("/" if "/" not in u else "")))
    return out


def src_sites(P, O, M):
    S = "congregation-sites"
    cands = site_candidates(M.rows)
    O.src(S, note=f"{len(cands)} congregation websites from the CRA T3010 web-address field (latest year), "
                  f"religious=Y, mapped, unique domain")
    got = {}

    def one(c):
        bn, host, url = c
        try:
            h = P.get(url)
        except Blocked as e:
            try:
                if "SSLError" in str(e) or "ConnectionError" in str(e):
                    url = url.replace("https://", "http://")
                    h = P.get(url)
                else:
                    raise
            except Blocked as e2:
                return bn, url, f"failed: {e2}", 0, 0
        pages = [(url, h)]
        links = []
        for m in re.finditer(r'(?is)<a\b[^>]*href="([^"#]+)"[^>]*>(.*?)</a>', h):
            href, txt = m.group(1), clean(m.group(2))
            full = urljoin(url, href)
            pu = urlparse(full)
            if pu.netloc.lower().removeprefix("www.") != urlparse(url).netloc.lower().removeprefix("www.") or \
                    re.search(r"\.(pdf|jpg|png|docx?|mp3|mp4)$|wp-content|/feed|login|account|donat|give|cart", full, re.I):
                continue
            if LINK_KW.search(txt) or LINK_KW.search(pu.path):
                score = (3 if re.search(r"worship|service|times|visit|new|sunday|mass|schedule", txt + pu.path, re.I) else 1)
                links.append((score, full))
        for _, l in sorted(set(links), key=lambda x: (-x[0], x[1]))[:2]:
            if l.rstrip("/") == url.rstrip("/"):
                continue
            try:
                pages.append((l, P.get(l)))
            except Blocked:
                pass
        nslot = 0
        name = M.by_bn[bn]["name"]
        found = []
        if not any(re.search(r"\bRegina\b", clean(ph)) for _, ph in pages):
            return bn, url, "skipped: site never mentions Regina (domain may have changed hands)", 0, 0
        for pu, ph in pages:
            for sl in text_slots("\n".join(html_lines(ph)), require_activity=True):
                sl["url"] = pu
                found.append(sl)
        # one slot per (day, start): keep the most specific kind
        pr = {"worship": 0, "youth": 1, "study": 2, "meal": 3, "community": 4, "other": 5}
        best = {}
        for sl in found:
            k = (sl["day"], sl["start"])
            if k not in best or pr.get(sl["kind"], 9) < pr.get(best[k]["kind"], 9):
                best[k] = sl
        diocesan = {r["bn"] for r in O.weekly if r["source"] in ("archregina", "anglican-quappelle", "oca")}
        for sl in best.values():
            if bn in diocesan and sl["kind"] == "worship":
                continue      # diocesan directory already gives this parish's worship times
            O.add_weekly(S, name, bn, "high", sl["day"], sl["start"], sl["end"], sl["kind"], sl["lang"], sl["url"],
                         note="site text: " + sl["evidence"])
            nslot += 1
        nev = 0
        if re.search(r"tribe-events|wp-json/tribe", h):
            before = O.sources.get(S, {}).get("events", 0)

            def keep(title, vname, vcity, vaddr, cats, _bn=bn):
                if vname or vaddr:
                    if vcity and vcity.lower() != "regina":
                        return None, None, "none", vname
                    if HOME_RE.search(f"{vname} {vaddr}"):
                        return None, None, "none", vname
                    own = M.by_bn[_bn]
                    vt = {t for t in norm_tokens(vname) if len(t) > 3}
                    if len(vt & own["_ntok"]) < min(2, len(vt) or 1) and not \
                            (vaddr and re.sub(r"\W", "", vaddr.lower())[:8] in re.sub(r"\W", "", own.get("place_name", "").lower())):
                        return None, None, "none", vname     # another organisation's venue
                    return ", ".join(x for x in (vname, vaddr, vcity) if x), _bn, "high", vname
                return None, None, "none", title
            tribe_events(P, O, M, S, f"{urlparse(url).scheme}://{urlparse(url).netloc}", keep_venue=keep)
            nev = O.sources[S]["events"] - before
        return bn, url, "ok", nslot, nev

    with ThreadPoolExecutor(max_workers=4) as ex:
        for bn, url, st, ns, ne in ex.map(one, cands):
            got[bn] = (url, st, ns, ne)
    O.site_results = got


# ============================================================================ write
def write_all(P, O, M):
    os.makedirs(OUT, exist_ok=True)
    wk_cols = ["bn", "congregation_name", "day", "start", "end", "end_estimated", "kind", "language", "source_url",
               "fetched_at", "basis", "source", "match_confidence", "notes"]
    # precedence: diocesan/directory sources over self-published site text for identical slots
    prio = {"archregina": 0, "oca": 0, "anglican-quappelle": 0, "elcic-sasksynod": 0, "knoxmet": 1,
            "gracemennonite": 1, "congregation-sites": 2}
    rows = sorted(O.weekly, key=lambda r: (prio.get(r["source"], 3)))
    seen, weekly = set(), []
    for r in rows:
        k = (r["bn"], r["day"], r["start"], r["kind"])
        if k in seen:
            continue
        seen.add(k); weekly.append(r)
    weekly.sort(key=lambda r: (r["congregation_name"], r["day"], r["start"]))
    with open(f"{OUT}/weekly.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=wk_cols); w.writeheader(); w.writerows(weekly)
    events = sorted(O.events, key=lambda e: (e["start"], e["congregation_name"]))
    with open(f"{OUT}/events.jsonl", "w", encoding="utf-8") as f:
        for e in events:
            f.write(json.dumps(e, ensure_ascii=False) + "\n")
    with open(f"{OUT}/unmatched.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["source", "source_name", "item", "detail", "source_url", "candidates"])
        w.writeheader(); w.writerows(O.unmatched)
    with open(f"{OUT}/matches.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["source", "source_name", "bn", "congregation_name", "method", "confidence",
                                          "score", "candidates"])
        w.writeheader(); w.writerows(M.records)
    with open(f"{OUT}/fetch_log.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f); w.writerow(["time", "status", "bytes", "url"]); w.writerows(P.log)
    summary = dict(generated=O.now.isoformat(timespec="seconds"), window_days=WINDOW_DAYS,
                   weekly_rows=len(weekly), events=len(events),
                   congregations_with_weekly=len({r["bn"] for r in weekly}),
                   congregations_with_events=len({e["bn"] for e in events}),
                   congregations_with_either=len({r["bn"] for r in weekly} | {e["bn"] for e in events}),
                   unmatched_items=len(O.unmatched),
                   sources={k: dict(status=v["status"], weekly=v["weekly"], events=v["events"], notes=v["notes"])
                            for k, v in O.sources.items()},
                   dropped={f"{a} | {b}": n for (a, b), n in sorted(O.dropped.items())},
                   robots=P.robots_notes)
    json.dump(summary, open(f"{OUT}/summary.json", "w"), indent=1)
    write_readme(P, O, M, weekly, events, summary)
    return summary


def write_readme(P, O, M, weekly, events, sm):
    L = []
    A = L.append
    A("# Regina congregation schedules (real, stated times)\n")
    A(f"Generated {sm['generated']} by `cities/regina/halo/schedules.py`. Re-run (from the project root):\n")
    A("```\n.geo/regina/events/.venv/bin/python cities/regina/halo/schedules.py          # live\n"
      ".geo/regina/events/.venv/bin/python cities/regina/halo/schedules.py --offline # reparse raw/ cache\n```\n")
    A("## Counts\n")
    A(f"- Congregations with real weekly times: **{sm['congregations_with_weekly']}** ({sm['weekly_rows']} weekly slots)")
    A(f"- Congregations with dated events (next {WINDOW_DAYS} days): **{sm['congregations_with_events']}** ({sm['events']} events)")
    A(f"- Congregations with either: {sm['congregations_with_either']} of {len(M.rows)} rows in congregations.csv")
    A(f"- Unmatched items for review: {sm['unmatched_items']} (unmatched.csv)\n")
    A("## Files\n")
    A("- `weekly.csv` - day 0=Sun..6=Sat, local America/Regina HH:MM. `end_estimated=Y` means no end was stated and "
      f"end = start + {DEFAULT_MIN} min. `basis=scheduled`. Extra columns: `source`, `match_confidence`, `notes` "
      "(the source text the slot was parsed from).")
    A("- `events.jsonl` - dated public events (RRULE-expanded for ICS). Extra fields: `congregation_name`, `location`, "
      "`end_estimated`, `source`, `match_confidence`.")
    A("- `matches.csv` - every source name -> bn decision (method, confidence, top candidates).")
    A("- `unmatched.csv` - items whose congregation could not be matched confidently; not in weekly/events.")
    A("- `fetch_log.csv`, `summary.json`, `raw/` (response cache).\n")
    A("## Sources\n")
    A("| source | status | weekly slots | events | notes |\n|---|---|---|---|---|")
    for k, v in sm["sources"].items():
        notes = "; ".join(v["notes"])[:600].replace("|", "/")
        A(f"| {k} | {v['status']} | {v['weekly']} | {v['events']} | {notes} |")
    A("")
    A("## Method\n")
    A("- **Weekly times are only written when the source states a weekday and a clock time.** Nothing is inferred "
      "from tradition, and recurring feed events are *not* converted into weekly slots.")
    A("- Archdiocese of Regina: the parish index lists each parish with its town in bold; only `(Regina)` entries are "
      "fetched. Each parish page's *Mass Times* tab is a list of Day / Time / Language blocks.")
    A("- Anglican Diocese of Qu'Appelle: every `/churches/` page in the sitemap is fetched once and kept if its "
      "address is `Regina, SK`; times come from the free-text schedule (monthly items such as 'First Saturday' are skipped).")
    A("- OCA directory: the two Regina parishes (Romanian Episcopate) - `<time> <service>` / `<day phrase>` pairs; "
      "'Great Feasts' lines skipped.")
    A("- Free-text parser (Anglican, Knox-Met, Grace Mennonite, congregation sites): `<Day>[s] ... <time>[-<time>]` "
      "within 70 characters (or `<time> ... <Day>`), am/pm required, rejected if the context is seasonal "
      "(Christmas/Easter/dates), not weekly (first/last/monthly/every other) or office/opening hours; on congregation "
      "sites an activity word (worship/service/mass/youth/study/meal ...) must be nearby.")
    A("- Congregation sites: the CRA T3010 web address (latest year) of each religious, mapped congregation with a "
      "domain not shared with another charity; homepage + up to 2 same-site links that look like worship/visit/"
      "schedule pages. If the homepage uses The Events Calendar, its REST feed is read too (venue must be in Regina "
      "and not a home/online).")
    A("- Events kept: worship, meals/food programmes, youth, concerts, public talks/classes, public fundraisers, at the "
      "congregation's building or a named Regina venue. Dropped (counts below): funerals/memorials, weddings, "
      "baptisms, rentals/bookings, staff/council/committee/any 'meeting', rehearsals (unless a concert), counselling, "
      "RCIA/OCIA/inquiry, 12-step/support groups, home blessings, events with no/private/online location, all-day "
      "feast markers with no time. Personal names (clergy honorific + name, 'featuring X Y') are stripped from titles.")
    A("- skeparchy.org has no venues: entries are kept only when the title starts `Regina –` and the event sits in "
      "exactly one of the two Regina parish categories (St. Athanasius cat 19, St. Basil cat 20), i.e. the parish's "
      "own church. Moose Jaw / Candiac / Montmartre etc. entries in the same categories are dropped.")
    A("- Matching: reviewed aliases for known names, otherwise distinctive-token Jaccard on the charity name "
      "(saint tokens must agree) with a denomination bonus/penalty; < 0.6 or a near-tie goes to unmatched.csv.\n")
    A("## Robots / access notes\n")
    for h, n in sorted(P.robots_notes.items()):
        A(f"- `{h}`: {n}")
    A("- `calendar.google.com/robots.txt` is `Allow: /$` + `Disallow: /`, so the St. Cecilia and Grace Mennonite public "
      "ICS feeds are **not** collected (they were reachable, but robots forbids automated fetching). St. Cecilia still "
      "gets weekly Mass times from the archdiocese and Grace Mennonite from its own Worship page.")
    A("- No logins, captchas or challenge pages were passed; blocked hosts were not retried with another User-Agent.\n")
    A("## Dropped events\n")
    for k, n in sm["dropped"].items():
        A(f"- {k}: {n}")
    A("")
    A("## What each congregation got\n")
    A("| bn | congregation | weekly slots | events | sources |\n|---|---|---|---|---|")
    per = defaultdict(lambda: [0, 0, set()])
    for r in weekly:
        per[r["bn"]][0] += 1; per[r["bn"]][2].add(r["source"])
    for e in events:
        per[e["bn"]][1] += 1; per[e["bn"]][2].add(e["source"])
    for bn, (w, e, s) in sorted(per.items(), key=lambda x: M.by_bn[x[0]]["name"].lower()):
        A(f"| {bn} | {M.by_bn[bn]['name'][:60]} | {w} | {e} | {', '.join(sorted(s))} |")
    A("")
    sr = getattr(O, "site_results", {})
    if sr:
        A("## Congregation websites tried\n")
        A("| bn | congregation | url | result | weekly | events |\n|---|---|---|---|---|---|")
        for bn, (u, st, ns, ne) in sorted(sr.items(), key=lambda x: M.by_bn[x[0]]["name"].lower()):
            A(f"| {bn} | {M.by_bn[bn]['name'][:45]} | {u} | {st[:70].replace('|', '/')} | {ns} | {ne} |")
        A("")
    A("## Gaps\n")
    faith = [r for r in M.rows if r.get("halo_basis") == "faith" and r.get("religious") == "Y" and r["_located"]]
    miss = [r for r in faith if r["bn"] not in per]
    A(f"- {len(miss)} mapped religious congregations have no stated time from any source and keep the tradition "
      "estimate: " + ", ".join(sorted(r["name"].title()[:40] for r in miss)) + ".")
    srcs = sm["sources"]
    for k, msg in [("elcic-sasksynod", "Lutheran (ELCIC) synod directory unavailable to this collector"),
                   ("gocregina", "Greek Orthodox (gocregina.com) feed unavailable (bot challenge; not bypassed)"),
                   ("st-cecilia-gcal", "St. Cecilia Google Calendar not collected"),
                   ("grace-mennonite-gcal", "Grace Mennonite Google Calendar not collected")]:
        if srcs.get(k, {}).get("status") == "failed":
            A(f"- {msg}: " + "; ".join(srcs[k]["notes"])[:300])
    if srcs.get("knoxmet", {}).get("events", 0) == 0:
        A("- Knox-Met's Tribe event feed returned no events in the window; only its homepage Sunday time is used.")
    A("- Recurring dated services in feeds (e.g. skeparchy Sunday Divine Liturgy) are NOT turned into weekly.csv "
      "slots; use events.jsonl for those parishes.")
    A("- Site text is the congregation's own statement and may be stale (e.g. seasonal changes); a site that "
      "lists two campuses (Hillsdale) yields both campuses' times on the one bn.")
    A("- Weekday Masses are included as worship slots (small attendance) - weight them down in the halo if needed.")
    open(f"{OUT}/README.md", "w", encoding="utf-8").write("\n".join(L) + "\n")


# ============================================================================ main
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--offline", action="store_true", help="reparse raw/ cache, no network")
    ap.add_argument("--no-sites", action="store_true", help="skip the per-congregation website pass")
    a = ap.parse_args()
    P = Polite(offline=a.offline)
    M = Matcher(load_congregations())
    O = Out(M)
    steps = [src_archregina, src_skeparchy, src_google_ics, src_gocregina, src_knoxmet, src_gracemennonite,
             src_anglican, src_oca, src_sasksynod]
    if not a.no_sites:
        steps.append(src_sites)
    for fn in steps:
        t = time.time()
        try:
            fn(P, O, M)
        except Exception as e:     # one broken source must not sink the run
            O.src(fn.__name__.replace("src_", ""), status="failed", note=f"crash: {type(e).__name__}: {e}")
        print(f"{fn.__name__:22s} {time.time() - t:6.1f}s  weekly={len(O.weekly)} events={len(O.events)}", flush=True)
    P.save_state()
    sm = write_all(P, O, M)
    print(json.dumps({k: sm[k] for k in ("weekly_rows", "events", "congregations_with_weekly",
                                          "congregations_with_events", "unmatched_items")}))
    for k, v in sm["sources"].items():
        print(f"  {k:22s} {v['status']:7s} weekly={v['weekly']:3d} events={v['events']:3d}")


if __name__ == "__main__":
    main()
