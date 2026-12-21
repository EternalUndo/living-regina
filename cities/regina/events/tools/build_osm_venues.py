"""Extract named public venues in Regina from the local OSM extract into ref/osm_venues.csv.
One-off helper (re-run when ../osm/region.osm.pbf is refreshed). Uses an on-disk node index to keep RAM small."""
import csv, os, sys, tempfile
import osmium
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PBF = os.path.join(HERE, "..", "osm", "region.osm.pbf")
OUT = os.path.join(HERE, "ref", "osm_venues.csv")
BBOX = (-104.80, 50.36, -104.45, 50.54)
KEEP = {
    "amenity": {"arts_centre", "theatre", "library", "community_centre", "events_venue", "university", "college",
                "cinema", "music_venue", "conference_centre", "exhibition_centre", "townhall", "social_centre", "nightclub"},
    "leisure": {"sports_centre", "stadium", "ice_rink", "park", "fitness_centre", "sports_hall", "swimming_pool", "water_park"},
    "tourism": {"museum", "gallery", "attraction"},
    "building": {"university", "college", "civic"},
}
class H(osmium.SimpleHandler):
    def __init__(s, w): super().__init__(); s.w = w; s.n = 0
    def _kind(s, tags):
        for k, vals in KEEP.items():
            v = tags.get(k)
            if v in vals:
                if k == "leisure" and v == "swimming_pool" and tags.get("access") not in ("yes", "public", None): return None
                if k == "leisure" and v == "swimming_pool" and tags.get("access") is None: return None
                return f"{k}={v}"
        return None
    def _emit(s, o, lon, lat):
        name = o.tags.get("name")
        if not name: return
        kind = s._kind(o.tags)
        if not kind: return
        if not (BBOX[0] <= lon <= BBOX[2] and BBOX[1] <= lat <= BBOX[3]): return
        addr = " ".join(x for x in (o.tags.get("addr:housenumber"), o.tags.get("addr:street")) if x)
        s.w.writerow([name, kind, f"{lat:.6f}", f"{lon:.6f}", addr, f"{'n' if isinstance(o, osmium.osm.Node) else 'w'}{o.id}"]); s.n += 1
    def node(s, n):
        if n.tags and n.location.valid(): s._emit(n, n.location.lon, n.location.lat)
    def way(s, w):
        if not w.tags or not w.tags.get("name"): return
        if not s._kind(w.tags): return
        pts = [(nd.lon, nd.lat) for nd in w.nodes if nd.location.valid()]
        if pts: s._emit(w, sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts))
with open(OUT, "w", newline="") as f:
    w = csv.writer(f); w.writerow(["name", "kind", "lat", "lon", "osm_addr", "osm_id"])
    idx = tempfile.NamedTemporaryFile(dir=os.path.join(HERE, "ref"), delete=False).name
    h = H(w); h.apply_file(PBF, locations=True, idx=f"sparse_file_array,{idx}")
    os.unlink(idx)
print("venues:", h.n, "->", OUT)
