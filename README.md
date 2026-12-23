# Living Regina

**A miniature Regina, Saskatchewan, running on the city's own open data.** Buses move where they really are, the light and
weather are today's, Wascana Lake freezes with the temperature, and libraries, rinks and community events light up while they
are open.

**See it live: [living.breakwest.ca](https://living.breakwest.ca)**

Built on [Living Boston](https://github.com/RealMithrandir/living-boston) by [Philip Anderson](https://pja.fyi) (MIT licence),
part of [Living World](https://world.pja.fyi). Everything about Regina is in [`cities/regina`](cities/regina); the engine is
Living Boston's, with some additions for street life, community places and density.

## Privacy

The site is open to anyone, so what it sends is made safe to copy ([`cities/regina/privacy.ts`](cities/regina/privacy.ts)):

- Building permits on homes are shown by neighbourhood, week and price range, at an approximate point. No address, permit
  number, contractor or owner.
- Residents are averaged over 200 m squares, and squares with fewer than 20 people are left blank.
- Organizations known only by a mailing address, which can be someone's home, are left out.
- Emergency responses and street life are simulated. They are not real incidents or people.

## Data

City of Regina open data (Open Government Licence - Regina), Statistics Canada, Environment and Climate Change Canada, NRCan
LiDAR, CRA charity listings, OpenStreetMap contributors (ODbL), Overture Maps, and Transit Live for bus positions. Sources,
terms and limits are listed in [`cities/regina/registry/sources.json`](cities/regina/registry/sources.json). An independent
project, not affiliated with the City of Regina or Regina Transit.

## Run it

`CITY=regina npm run bake` builds the map from the sources above, then `CITY=regina npm run build` and
`CITY=regina npm start`. Some layers read local data files that are not in this repository; without them those layers stay empty.

---

*The engine's own README follows.*

# Living Boston

**A miniature Boston that runs on the real city's data.** Trains, buses, ships and planes move where they really are.
The harbor rises with the tide gauge. Dusk falls when the sun sets over the city.

**See it live: [boston.pja.fyi](https://boston.pja.fyi)**

By [Philip Anderson](https://pja.fyi). Part of [Living World](https://world.pja.fyi), a globe of places other people have built.

**Build your own city:** [Start a city](docs/NEW_CITY.md). One command makes its folder and another builds its map from worldwide open data.

![Downtown Boston, the harbor and Logan at golden hour](docs/media/skyline.jpg)

It began as a question: what would a city look like if its open data were not a dashboard but a place? Boston publishes its buildings in
3D, its trains by the second, its potholes, permits and tides. Living Boston puts them in one scene you can look at for an hour. It is
an independent experiment built with AI-assisted development.

| | |
|---|---|
| ![Back Bay after dark](docs/media/night.jpg) | ![A JetBlue A320 near Logan](docs/media/logan.jpg) |
| ![Trains in the tunnels under downtown](docs/media/underground.jpg) | ![Snow preview over Beacon Hill](docs/media/snow.jpg) |
| ![An 1890 atlas of Back Bay under today's buildings](docs/media/past.jpg) | ![Trinity Church with its public record](docs/media/record.jpg) |
| ![Back Bay in 1880, on the atlas of 1874](docs/media/year.jpg) | ![The Freedom Trail at Boston Common, with the rangers' narration](docs/media/tour.jpg) |

## What it does

- **A real city.** 116,000 buildings and bridges from Boston's official 3D model, 640,000 more across the metro, raised with LiDAR.
  Two million trees stand where LiDAR saw canopy. Terrain, coast, streets and 74,000 street lamps are in their places.
- **Real motion.** 700 to 900 MBTA vehicles, aircraft, ships, ferries and shuttles on a weekday, snapped to their tracks and routes
  and moved smoothly. Follow any of them. Go underground and watch the subway.
- **Real conditions.** Sun, moon, cloud, rain, snow, visibility, wind, waves and tide shape the scene. At night the harbor
  and the Charles reflect the actual skyline, light by light.
- **A city that notices things.** A rules engine reads across sources: *"Gale warning until Mon 10:00 PM coincides with 5 fallen-tree
  reports."* Each note says whether it is observed, a correlation or an inference, and what it rests on.
- **A record for every building.** Click one of Boston's 116,000 buildings: when it was built, what it is, its size, owner of record,
  assessed value, landmark status, style and makers from the state's historic inventory, energy use, and any project planned for it.
  837 of them also open with what Wikipedia says and a picture.
- **Tours.** Seven National Park Service tours, the Freedom Trail and the Black Heritage Trail among them: the camera goes stop to stop
  while the rangers' narration plays, with each stop's story and picture beside it.
- **Ride along.** Pick any bus, train, ferry or plane and ride behind it as it turns; the ground opens when a train goes into a tunnel.
- **The city in a year.** One slider from 1800 to what is to come. Buildings appear in the year they were built, the atlas of the time
  lies under them, and one step past today shows what is approved. Press play to watch Boston fill in.
- **The ground in the past.** Lay a historic atlas or an air photograph under today's buildings: 133 atlases from 1798 to 1938 and
  seven sets of air photographs from the 1990s to 2025, chosen in the time panel for the place in view.
- **The city to come.** Switch on the 344 buildings that are approved or rising, from the City's own 3D models: approved in blue, under
  construction in amber, each with its project.
- **Under the city.** Switch on the shoreline before the land was filled, the lots standing on wood pilings, 800 groundwater wells
  with their latest readings, road tunnels, the power grid's backbone, and where a 1% flood reaches after 9, 21 and 36 inches of sea level rise.
- **Breadth.** 182 sources in use, 153 of them live feeds that need no key: transit alerts and elevators, Bluebikes, 311, permits, development, museum nights, home games,
  buoys, river gauges, whale-listening hydrophones, satellite passes, earthquakes, webcams.
- **Also:** 48 hours of playback, search, neighborhoods, saved and shareable views, weather and time previews, ambient mode, source health.

Every item shows its source, its age, and whether it is *observed, estimated, scheduled, historical* or *simulated*.

## Run it

Needs Node 22.12 or newer. Node 20.19 and later 20 releases also work.

```sh
git clone https://github.com/RealMithrandir/living-boston && cd living-boston
npm install
sh tools/get-city.sh     # about 200 MB of baked city, checksum verified
npm run build
npm start                # http://localhost:8787
```

No keys are needed. `npm run dev` gives hot reload on port 5173.

**Rebuild the city yourself** instead of downloading it: `npm run bake`. For Boston it fetches OpenStreetMap, Overture, the City's 3D
scene layer and USGS LiDAR (about 3 GB), and takes about 15 minutes and 10 GB of memory. Needs [uv](https://docs.astral.sh/uv/).

**Deploy it** on a small server with Docker and Cloudflare: [docs/DEPLOY.md](docs/DEPLOY.md). Measured: 400 live viewers use under 7% of one
core and 120 MB of memory.

## How it works

```
 public sources ──► adapters ──► store ──► one shared stream ──► browser
                       │           ├──► rules ──► observations
                       │           └──► SQLite history
 OSM · 3D model · LiDAR ──► bake ──► 200 MB of compressed tiles ──► browser
```

Beside the tiles sit three small layers a city may bake: a record for each building, lines such as an old shoreline or a flood line, and a
list of maps of earlier years, whose tiles the server relays from their makers.

Three.js with hand-written shaders, one Node process, SQLite, server-sent events. No map library, no UI framework, no external
services. Each source is one small file; adding one needs no core changes. Everything about Boston is in `cities/boston/`. Details: [ARCHITECTURE.md](ARCHITECTURE.md),
[writing an adapter](docs/ADAPTERS.md).

## Data

447 sources were investigated and recorded, including the ones that did not work out: [DATA_SOURCES.md](cities/boston/DATA_SOURCES.md). The main ones are the
City of Boston, MBTA, OpenStreetMap, Overture, USGS, NOAA and the National Weather Service, adsb.fi and adsb.lol, Open-Meteo,
Open Waters AIS, Bluebikes, Cambridge and Somerville, iNaturalist and WHOI, and for the records, old maps and what lies under the city: Boston's
assessor, MassGIS, the Massachusetts Historical Commission, the Boston Groundwater Trust and the Leventhal Map & Education Center. Licenses and attribution: [DATA_LICENSES.md](DATA_LICENSES.md).

Free keys add more. Copy `.env.example` to `.env`: a National Park Service key for park events, MassDOT for work zones, TomTom for road
speeds, and an MBTA key for a higher request limit. The work zone and road speed adapters are written but have not yet run against their live services.

Privacy by design: no 311 text or photos, crime and fire records only as day-old aggregates, and no military, police, medical or
privacy-flagged aircraft. Building records
show what the City's assessor publishes, the owner of record and assessed value included, but not the owner's mailing address.

## Other cities

People are building this for other places. They are on a globe at [Living World](https://world.pja.fyi). Add yours to
[the list](https://github.com/RealMithrandir/living-world#add-a-city), or ask for one. Questions and progress go in
[Discussions](https://github.com/RealMithrandir/living-boston/discussions).

A city is one folder, `cities/<id>/`, and the engine around it names no place. To start yours, fork this repository, clone your
fork, and give the city a name and the coordinates of its centre:

```sh
npm install
npm run new-city -- lisbon "Lisbon" 38.72 -9.14
CITY=lisbon npm run bake      # buildings, terrain, water and streets from worldwide open data
CITY=lisbon npm run dev       # http://localhost:5173
```

The bake needs [uv](https://docs.astral.sh/uv/) and a few minutes. All of it runs on Linux and macOS, and on Windows inside WSL.

That gives your streets with live aircraft, ships, weather, satellites, earthquakes and wildlife on the first day, with no code.
Transit that publishes GTFS-realtime is one entry in a file. The rest is local feeds, one small file each:
**[docs/NEW_CITY.md](docs/NEW_CITY.md)**. `cities/boston/` is the full example and `cities/seattle/` the small one.

A fork that only adds its own folder pulls engine updates without conflicts. Fixes and features every city can use are welcome
back here as pull requests: [CONTRIBUTING.md](CONTRIBUTING.md). The worldwide bake was adapted from the one in
[living-kerry](https://github.com/seanhorgan/living-kerry) and [living-dublin](https://github.com/seanhorgan/living-dublin).

Each city keeps its own data terms: carry the OpenStreetMap attribution with the tiles and read the terms of your local feeds. The
default aircraft feed is for personal, non-commercial use.

### If you fork it

Two things I ask:

- **Keep the credit.** About shows "Built on Living Boston" and "Part of Living World" for every city. It is one line, and it is
  how people find the other places.
- **Add your place to Living World.** Send a pull request or open an issue on
  [its list](https://github.com/RealMithrandir/living-world#add-a-city), and it joins the globe at
  [world.pja.fyi](https://world.pja.fyi). You can show your own name and link there.

Write your own words too. Your city's title, description and link preview come from `cities/<id>/city.json`, with your name (`by`)
and an email signup if you want one (`newsletter`). Boston's description and numbers are Boston's: the counts in this README are
checked against Boston's registry and will not be right for another place.

## Using it

Drag to pan, right-drag to turn and tilt, scroll to zoom. On touch, pinch and twist. Click anything; double-click a vehicle to ride along.
`/` search · `L` layers · `P` places · `T` time and playback · `U` underground · `M` ambient · `H` hide interface · `?` about

Click a building for its record, and a vehicle to follow it or ride along. Tours are in the places panel (`P`). The layers panel has a group, Under the city, that is off until you switch it on. The time panel has
a slider, The city in a year; a chooser, The ground in the past, listing the old maps that cover the place in view; and a switch,
The city to come.

## Known limits

- An alpha. Tuned on a desktop GPU and tried in Chrome on Linux and Windows and on a phone. Safari, Firefox and integrated graphics
  get lighter settings but little real testing. Settings shows which GPU and quality tier are in use. On a laptop with two GPUs, make sure the browser uses the fast one.
- Street cars, lit windows and some lamps are simulated. Tree species and small roofs outside Boston are stylized.
- MBTA vehicles run 5 to 20 seconds behind, by design. Flight routes come from community schedules and can be wrong.
- Outside Boston and Cambridge, heights date from 2013–14 LiDAR.
- Building records are Boston's only so far, and are kept by lot: a garage shows its house's record. Years before 1940 are often the
  assessor's round guess, shown as "c. 1900".
- In a past year, a building shows from the year the assessor gives its lot, which for old buildings is often a round guess and
  sometimes the year of a rebuilding. Buildings with no recorded year, and everything outside Boston, always show. Streets, trees and
  traffic are today's, and an old map stays bright at night.
- Buildings to come stand among today's, including any they will replace, and cast no shadows.
- The lines under the city are thin and cannot be clicked yet. Water mains, sewers, gas mains and local power lines are absent because
  nobody publishes them.
- Ships are heard by volunteer receivers on shore, so coverage of the harbor varies and a vessel can drop out for a while.
- No road speeds or work zones without keys, and no power outages for Boston without a better source.

More in [ROADMAP.md](ROADMAP.md).

## Development

[CONTRIBUTING.md](CONTRIBUTING.md) says what to send and how. `npm test` · `npm run typecheck` · `npm run probe -- '^mbta' 20` runs adapters against the real feeds · `npm run registry` rewrites the
source report from a running server · `tools/dev/` has screenshot, load, soak and film tools (Chromium via `npx playwright install chromium`).

Code is [MIT](LICENSE). Data keeps its own licenses. Not affiliated with or endorsed by the MBTA, the City of Boston or any data provider.
Not for navigation or safety decisions.
