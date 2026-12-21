"""Extract sport venues in Regina from the local OSM extract into ref/osm_sports.csv.
One-off helper (re-run when ../osm/region.osm.pbf is refreshed), used by collect.py for sports_facilities.json
and for event venue points: major venues (Mosaic Stadium, Brandt Centre, Co-operators Centre) are not in the
City ParksAndAmenities layer, so their points come from here (centroid of the OSM outline), never typed in.
Keeps: named leisure=stadium/sports_centre/ice_rink/pitch/track/sports_hall/golf_course/public pool, plus
named buildings whose name looks like a sport venue (the REAL arenas are tagged only building=yes).
Output dir: EVENTS_DIR (default: the .geo/regina/events data dir next to the OSM extract)."""
import csv, os, re, tempfile
import osmium
HERE = os.environ.get("EVENTS_DIR") or "/home/ubuntu/claude/living-regina/.geo/regina/events"
PBF = os.path.join(HERE, "..", "osm", "region.osm.pbf")
OUT = os.path.join(HERE, "ref", "osm_sports.csv")
BBOX = (-104.80, 50.36, -104.45, 50.54)
LEISURE = {"stadium", "sports_centre", "ice_rink", "pitch", "track", "sports_hall", "golf_course", "swimming_pool"}
BUILDING_NAME = re.compile(r"\b(arena|stadium|curling|field ?house|sportplex|co-?operators centre|brandt centre|rink|aquatic)\b", re.I)

def kind_of(t):
    le = t.get("leisure")
    if le in LEISURE:
        if le == "swimming_pool" and t.get("access") not in ("yes", "public"): return None
        return f"leisure={le}"
    if t.get("building") and BUILDING_NAME.search(t.get("name", "")): return "building"
    return None

class H(osmium.SimpleHandler):
    def __init__(s, w): super().__init__(); s.w = w; s.n = 0
    def _emit(s, t, lon, lat, oid):
        name = t.get("name"); k = kind_of(t)
        if not name or not k: return
        if not (BBOX[0] <= lon <= BBOX[2] and BBOX[1] <= lat <= BBOX[3]): return
        addr = " ".join(x for x in (t.get("addr:housenumber"), t.get("addr:street")) if x)
        s.w.writerow([name, k, t.get("sport", ""), f"{lat:.6f}", f"{lon:.6f}", addr, t.get("operator", ""), oid]); s.n += 1
    def node(s, n):
        if n.tags and n.location.valid(): s._emit(n.tags, n.location.lon, n.location.lat, f"n{n.id}")
    def area(s, a):   # closed ways and multipolygon relations (Mosaic Stadium is a relation)
        if not a.tags.get("name") or not kind_of(a.tags): return
        pts = [(nd.lon, nd.lat) for ring in a.outer_rings() for nd in ring if nd.location.valid()]
        if pts:
            oid = f"w{a.orig_id()}" if a.from_way() else f"r{a.orig_id()}"
            s._emit(a.tags, sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts), oid)

with open(OUT, "w", newline="") as f:
    w = csv.writer(f); w.writerow(["name", "kind", "sport", "lat", "lon", "osm_addr", "operator", "osm_id"])
    idx = tempfile.NamedTemporaryFile(dir=os.path.join(HERE, "ref"), delete=False).name
    h = H(w); h.apply_file(PBF, locations=True, idx=f"sparse_file_array,{idx}")
    os.unlink(idx)
print("sport venues:", h.n, "->", OUT)
