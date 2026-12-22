# Regina public community events (first collector)

Inputs for a time-aware "community soft impact" map layer: when and where public, community-facing
activity happens in Regina (skating, library programs, concerts, games, museum days, drop-in swims...).

First run: 2026-12-21, window 2026-12-21 to 2027-02-19 (60 days). Full numbers are in `summary.md`.

## Files

| file | what |
|---|---|
| `sources.csv` | every source checked (53 rows): feed type/URL, robots/terms notes, cadence, volume, works Y/N |
| `collect.py` | the collector (single script, Python 3.12, venv in `.venv/`) |
| `events.jsonl` | normalised events, one JSON object per line |
| `sports_facilities.json` | static sport-facility layer: 628 points (City ParksAndAmenities + OSM major venues + Currie Field), see below |
| `rinks.geojson` | outdoor rinks + speed oval + indoor arenas (City Open Data points) joined to the status table on regina.ca/rinks |
| `summary.md` / `summary.json` | counts by source x category, % geocoded, dropped counts, per-request HTTP log |
| `ref/city_amenities.geojson` | City Open Data ParksAndAmenities layer 1 (refreshed on each run) |
| `ref/osm_venues.csv` | 442 named public venues from the local OSM extract (`tools/build_osm_venues.py`) |
| `ref/osm_sports.csv` | 68 named sport venues (stadium/arena outlines incl. multipolygons) from the OSM extract (`tools/build_osm_sports.py`, ~0.5 GB RAM one-off) |
| `raw/` | last raw response from each request (lets you re-parse with `--offline`) |

## Run

```
# code lives here (cities/regina/events), output in .geo/regina/events (EVENTS_DIR); nightly via living-regina-events.timer
EVENTS_DIR=/home/ubuntu/claude/living-regina/.geo/regina/events /home/ubuntu/claude/living-regina/.geo/regina/events/.venv/bin/python collect.py   # ~2 min, ~65 MB
.venv/bin/python collect.py --no-html    # only machine-readable feeds (skips the 3 City HTML pages)
.venv/bin/python collect.py --offline    # re-parse raw/ without network
.venv/bin/python collect.py --sport-days 366   # window for team season schedules (default 366 days)
TICKETMASTER_API_KEY=... .venv/bin/python collect.py   # also pulls the Ticketmaster Discovery API
```

## Event record

`id` (`source:native`; recurring occurrences get `:YYYYMMDDTHHMM`), `source`, `title`,
`category` (skating, sport, music, arts, library, family, market, festival, education, community, worship, other),
`start`/`end` (ISO 8601 with the -06:00 Regina offset; RRULEs expanded inside the window), `all_day`,
`venue_name`, `address`, `lat`, `lon`, `cost` (free/paid/null when the listing doesn't say), `url`,
`basis` (always `scheduled`), `fetched_at`. There are also two extra fields: `geocode` (how the point was
found) and `also_in` (ids of duplicates that were merged into this record).

Events that started before the window but are still running are kept (exhibitions, IMAX runs). The
Science Centre's IMAX films come through as one long "run" record each, with no showtimes.

## First-run results (60 days)

860 events. 99.9% are geocoded: 619 have coordinates from the feed itself, the rest come from City address
points, City amenities or the venue table + OSM. One YWCA event has no location.

| source | events | notes |
|---|---:|---|
| rpl (Regina Public Library, 14 locations) | 607 | official Communico iCal, with GEO for each branch |
| city_public_skate (indoor arenas) | 112 | regina.ca/rinks: weekly free skates + School's Out skates |
| city_rec (4 leisure centres) | 61 | recreation.regina.ca 7-day widget: **covers only 7 days** |
| cougars (U of R home games) | 32 | Sidearm ICS, filtered to Regina venues |
| rsm (Royal Sask Museum) | 16 | |
| sasksciencecentre | 12 | |
| conexus | 11 | |
| uregina | 8 | |
| ywca | 1 | |

By category: library 604, skating 112, sport 85, family 23, arts 16, education 11, music 4, community 3, festival 2.

Before output, 67 items were removed by the privacy filter, 7 closure notices were dropped, 1 untitled item
was dropped, and 3 cross-listed duplicates were merged.

Rinks: `rinks.geojson` has 99 features (89 outdoor rink/shelter points, 1 speed oval, 8 indoor arenas, plus
1 rink that appears only on the status page). All 41 outdoor sites listed were **Closed** on 2026-12-21
because of warm weather. The status is a snapshot from the moment of the run. The City says it updates
the page daily during warm spells.

## Sport events and facilities (added 2026-12-21)

Team season schedules are published months ahead, so `cougars`, `cfl` and `redsox` use a longer window
(`--sport-days`, default 366 days) than the 60-day community window. All are `category: sport`, `basis: scheduled`.
CFL and Red Sox publish kickoff/first-pitch times only, so `end` is null (not invented).

| source | events (2026-12-21 run) | how |
|---|---:|---|
| `cfl` (Roughriders home games + Grey Cup at Mosaic Stadium) | 11 | official cfl.ca/schedule/ page: the schedule data the server renders into the page (`__NUXT_DATA__`). 2027: 1 pre-season (May 14), 9 regular-season (May 21 - Oct 1), 114th Grey Cup (Nov 7). Playoff games appear once the CFL assigns a venue. |
| `redsox` (Regina Red Sox, WCBL, Currie Field) | 27 | official team schedule page, HTML (behind `--no-html`). Year from the page title, weekday must match. 2027: May 29 - Aug 3. |
| `cougars` (U of R) | 37 (was 32) | existing Sidearm ICS; the longer window adds the rest of the published feed (to Feb 22). |

Venue points: Mosaic Stadium, Brandt Centre and Co-operators Centre now use their own OSM outline centroids
(they share one City address point, 1700 Elphinstone); Currie Field uses the City address point for the club's
published address (750 Winnipeg St N, Mount Pleasant Sport Park).

**Not available (see `sources.csv`):**
* **Regina Pats (WHL)**: chl.ca / whl.ca / reginapats.com all serve a Cloudflare challenge (not bypassed). The
  HockeyTech feed needs a key that only exists inside the league's JavaScript (not extracted). REAL's calendar
  is an internal admin-ajax POST, not a feed. Options: the owner's own free Ticketmaster key
  (`TICKETMASTER_API_KEY`, connector already here, would also add Brandt Centre concerts), or ask the Pats/REAL for an ICS.
* **REAL/Co-operators Centre tournaments, curling, ringette**: no feed (REAL as above; Curling Canada and the
  provincial bodies publish nothing machine-readable for Regina). The 2027 Brier is in Saskatoon.
* **Saskatchewan Rush (NLL) and Saskatchewan Rattlers (CEBL)** play in Saskatoon, not Regina.
* **Regina Thunder (CJFL)**: no schedule or feed on its site yet (season Aug-Oct, Leibel Field). **Regina Riot**: domain does not resolve.
* **Sask Polytech** has no inter-institutional teams. **WCBL league site** (Sportzone): HTML only; the team site is used.

**`sports_facilities.json`** (`{generated, count, note, attribution, facilities: [...]}`); each facility has
`id` (`city:<GISID>`, `osm:<w|r|n id>` or `addr:...`), `name`, `kind`, `lon`, `lat`, `owner` (City data's
ASSET_OWNER - City / School Board - or the OSM operator tag; null when no dataset says), `season`, `address`,
`source`. `season` is the typical-use class of the facility type (summer = outdoor warm-season, winter = ice/snow
incl. arenas and curling, year-round = indoor), not an operating schedule.
* 608 from City Open Data ParksAndAmenities: 199 ball diamonds, 119 athletic fields, 105 basketball courts,
  89 outdoor rink/shelter points, 19 toboggan hills, 11 tennis/pickleball + 7 tennis + 1 indoor tennis,
  8 arenas, 7 ski trails, 6 crokicurl, 5 outdoor + 3 indoor pools, 4 skate parks, 4 leisure centres
  (Sandra Schmirler, North West, Sportplex, South), 4 golf, 4 lawn-bowling greens, 3 cricket, 2 curling clubs, etc.
  Playgrounds, spray pads and neighbourhood/community centres are not included.
* 8 major venues from OSM: Mosaic Stadium, Brandt Centre, Co-operators Centre, Fieldhouse, Lawson Aquatic
  Centre, CKHS and Canada Games Athletics Complex (U of R), Leibel Field; plus Currie Field (address point).
* 11 other named OSM sport venues not within 100 m of / not named like a City point (private golf clubs,
  YMCAs, Regina Climbing Centre, Lakeshore Tennis Club, Stockman's Arena, West Meadows Raceway, Rink on Wascana...).
* Callie Curling Club is in neither dataset, so it is missing.

## Method

* **Politeness.** Every request uses the same honest User-Agent
  (`ReginaCommunityEventsCollector/0.1 (non-commercial civic map research)`). robots.txt is checked for every
  URL, and there are at least 2.5 s between requests to a host, longer where the site sets Crawl-delay
  (Conexus 10 s, Cougars 30 s). Nothing is retried. The script refuses to continue on a bot challenge
  (`sg-captcha`, Cloudflare) and never sends verify=False, cookies or a browser identity.
* **Feeds first.** ICS is parsed with `icalendar` and RRULE/EXDATE are expanded with `recurring_ical_events`.
  Times without a timezone are treated as Regina local time. The script also reads the WordPress Tribe
  REST API, Squarespace `?format=json`, and the museum's calendar JSON.
* **City HTML (3 pages).** The City publishes no feed for public skates, rink status or drop-in schedules.
  The script reads one page of each kind and extracts only facts. Dates written as "Thursday, December 24"
  get the year whose weekday matches. If no year fits, the line is skipped rather than guessed.
  `--no-html` turns these sources off.
* **Geocoding.** The script tries these in order and records which one worked in `geocode`:
  1. coordinates in the feed;
  2. a curated public-venue regex table (`VENUES` in collect.py) whose coordinates come from City address
     points, City amenities or OSM, never typed in by hand;
  3. the street address matched against `/home/ubuntu/regina-data/property/address-points-with-vacancy.csv`
     (read-only), with N/E quadrant inference;
  4. City amenity names, e.g. "Murray Balfour Arena" matches "MURRAY BALFOUR";
  5. the source's own venue.
* **Privacy.** No contact names, emails or descriptions are stored. A regex drops support-group, counselling,
  medical, recovery, grief, ceremony and legal-clinic items before output (`PRIVATE_RE`). This run it removed
  67 items, for example the library's walk-in counselling sessions and Parkinson's/brain-injury groups.
  Online-only library events are dropped.
* **Dedupe.** Events are merged on normalised title + start hour + location (rounded to about 100 m). The
  venue's own feed wins over aggregators; the losers are listed in `also_in`.
* **Category.** Keyword rules run in priority order over the title. If none match, the source's default
  applies, then the description. All RPL events become `library` unless the title is clearly
  music/skating/festival/market.

## Licences / terms

* City of Regina Open Data (ParksAndAmenities, address points): Open Government Licence - Regina.
* regina.ca and recreation.regina.ca pages: "(c) City of Regina, all rights reserved". There is no clause
  against automated access, but the terms forbid "overburdening" the site. The collector makes one request
  per page per run and stores facts (times, places, status), not page text. If the map is published,
  attribute the City, and ideally ask the City for a feed.
* OSM-derived venue points (`ref/osm_venues.csv`): (c) OpenStreetMap contributors, ODbL. Attribution is
  required if published.
* Event feeds (RPL, Conexus, Science Centre, U of R, Cougars, YWCA, museum): the content is copyright of
  each organisation. The collector stores only title/time/venue/link and points back to the source `url`.
  None of these sites has terms that forbid reading a published calendar feed.
* RSM `/api/event/data` is undocumented (it is what the museum's own calendar page calls). It is
  allowed (no robots.txt) but not advertised. Confirm with the museum before production use.
* Squarespace sites' robots.txt blocks named AI crawlers (ClaudeBot, GPTBot, ...) and allows `*`. This
  collector is a plain scheduled script with its own UA, not one of those crawlers. If that distinction
  matters to the owner, drop the Science Centre source or ask the Centre.
* cfl.ca: robots allows all; the terms forbid robots that harvest data "for any commercial purpose". This
  collector is non-commercial and makes one request per run. Schedule facts only, linked back to cfl.ca.
* reginaredsox.com: robots allows; no terms found. One request per run; facts only.
* Ticketmaster (optional): the Discovery API terms require attribution and a key, and limit use to
  5,000 calls/day.

## Gaps: important organisations that publish nothing usable

* **Tourism Regina** (the City's own "Events" page defers to it), **Globe Theatre, Regina Symphony, Darke
  Hall, Artesian, CVAF, FROST, Agribition**: these are behind SiteGround's sg-captcha bot challenge and
  were not bypassed. Tourism Regina is the biggest single gap. Ask it for an ICS/JSON export or a partner
  feed; that one source would likely add community-association and festival events too.
* **FROST 2027** (February, Wascana Centre hub) falls inside the next window but is not captured, except
  for one Conexus brunch.
* **REAL District** (Brandt Centre, Co-operators Centre, the winter Farmers' Market, public skates and
  tournaments at the Co-operators Centre): HTML loaded by an internal admin-ajax POST, Crawl-delay 20, and the
  WP REST has no dates. **Regina Pats**: Cloudflare challenge; see "Sport events" above.
* **Downtown BID**: its robots.txt explicitly disallows the calendar exporter, so it was respected and skipped.
  **Warehouse District**: its schedule is an image.
* **MacKenzie Art Gallery, Casino Regina, The Exchange**: HTML only.
  **Wascana Centre/PCC** and **Sask Polytech**: unreachable from this VM (connect timeout / TLS chain).
* **City neighbourhood centres** (Albert Scott, Core Ritchie, Mamaweyatitan, etc.) and the **Leisure Guide**:
  PDF only. Their locations are in Open Data. **Regina Recreation Online** (ActiveNet) has no public API.
* **Community associations**: of about 25 sites, only Normanview has a feed (empty right now). Others
  are behind SiteGround challenges, are Wix/Weebly/Facebook-only, or are WordPress without an event plugin.
* **Eventbrite** has no public search API any more. **Showpass** (used by the Cougars and many local
  organisers) has no documented public API.
* **Regina Folk Festival** wound up in 2025 (its domain is parked). Winterruption no longer runs in Regina.
  **Farmers' Market** posts on social media only.
* City leisure-centre drop-ins cover **7 days only**. The 60-day picture is full only for library, arena
  skates, Cougars, museum, Conexus and the Science Centre.

## Refresh cadence (recommendation)

* Rink status (regina.ca/rinks): **daily** at about 07:30 from December to early March. It changes with
  the weather and is the most time-sensitive signal. At present this is part of a full run; it is cheap
  enough to run alone if needed.
* Full collector: **daily** (overnight, outside 06:00-09:00 Pacific). It is about 30 requests, about 2 min
  and about 65 MB RAM, which is safe next to the Minecraft server. This keeps the 7-day City widget
  continuous.
* Weekly is enough for RSM, the Science Centre, U of R and the YWCA if load ever matters. RPL and Conexus
  change daily.
* Re-run `tools/build_osm_venues.py` when `../osm/region.osm.pbf` is refreshed.
* Each season, re-check that the City arena page wording still parses: the skate count per arena in
  `summary.json` will drop to 0 if it changes.

## Owner decisions (2026-12-21)
- City of Regina HTML pages (rinks, arena skates, leisure-centre drop-ins): keep.
- Sask Science Centre (Squarespace; robots.txt names AI training crawlers such as ClaudeBot): keep. This collector is the
  owner's own low-volume script with its own honest User-Agent, which that robots.txt allows.
- Royal Saskatchewan Museum calendar JSON: keep (worth asking the museum before long-term reliance).
- cfl.ca schedule page (Roughriders): keep (decided 2026-12-22). Non-commercial, one request a night, schedule facts
  only, linked back to cfl.ca. Revisit if this map is ever used commercially.
