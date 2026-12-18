"""
Building shapes measured by LiDAR, for the bake (tools/bake/bake.py reads <G>/lidar/shapes.pkl when it exists).

For each Overture footprint, from surface minus ground (NRCan HRDEM, 1 m; 2023 Regina South where it has data, else the
City's 2017 survey; Open Government Licence - Canada):

  h       the main body's height: the 75th percentile of the roof outside any taller part, standing on the lowest roof
          level with a real share of the footprint (under 2 m: the outline holds open ground; draw the parts alone) (whole roof for small buildings,
          so houses keep their pitched roofs and are not raised by one chimney or tree)
  parts   taller parts standing on it, each [ring in local metres, height]: wherever the roof rises clearly above the body
          (>= 4 m and >= 25 %), over at least 30 m2. Repeated up to three levels, so a tower on a podium, or a dome, steps up.
  roof    'flat' | 'pitched' | 'unsure', from the roof's median slope (smoothed 3 m); 'rise' (eaves to ridge, m) when pitched
  spires  [x, y, radius, base, top] in local metres: a narrow peak at least 6 m above the roof it stands on, under 60 m2 at
          half its height and at least 6 m2 (one-pixel masts and noise are ignored).

A footprint the survey saw as ground (under 2.5 m) is left out, so buildings put up after the survey keep their bake height.

  CITY=regina python lidar_shapes.py <G>
"""
import os, pickle, sys
import duckdb, numpy as np, rasterio, shapely
from rasterio.features import rasterize, shapes as rshapes
from rasterio.warp import transform as rtransform
from rasterio.windows import Window, from_bounds
from scipy import ndimage

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '../../../tools/bake'))
from geo import fwd  # noqa: E402

G = sys.argv[1]
SURVEYS = [('2023', f'{G}/lidar/r2023-dsm.tif', f'{G}/lidar/r2023-dtm.tif'), ('2017', f'{G}/lidar/r2017-dsm.tif', f'{G}/lidar/r2017-dtm.tif')]
MIN_TIER_STEP, MIN_TIER_FRAC, MIN_TIER_AREA, LEVELS = 4.0, 0.25, 30.0, 3
SPIRE_RISE, SPIRE_MAX_AREA, SPIRE_MIN_AREA = 6.0, 60.0, 6.0
GROUND = 2.5
# roof slope (rise over run, median over the roof): flat below, pitched above (3/12 is 0.25)
SLOPE_FLAT, SLOPE_PITCH = 0.09, 0.16

con = duckdb.connect()
rows = con.execute(f"select id, wkb, coalesce(class, ''), coalesce(name, '') from '{G}/overture/building.parquet'").fetchall()
# spires only where one belongs: a tree crown over a house roof looks the same to the survey
import pickle as _p, re as _re
_L = _p.load(open(f'{G}/osm/layers.pkl', 'rb'))
# places of worship, and the Legislative Building for its dome (City Hall's rooftop mast is not a spire)
WORSHIP = _re.compile(r'church|cathedral|chapel|basilica|temple|mosque|synagogue|gurdwara|parish|legislative', _re.I)
WCLS = {'church', 'cathedral', 'chapel', 'religious', 'temple', 'mosque', 'synagogue'}
geo = shapely.from_wkb([bytes(r[1]) for r in rows]); cent = shapely.get_coordinates(shapely.centroid(geo))
_loc = shapely.transform(geo, lambda c: np.column_stack(fwd(c[:, 0], c[:, 1])))
_ob = [(g, t or '', nm or '') for g, t, nm, *_ in _L.get('osm_building', [])]
_a, _b = shapely.STRtree([g for g, _, _ in _ob]).query(_loc, predicate='intersects')
holy = np.array([r[2] in WCLS or bool(WORSHIP.search(r[3])) for r in rows])
for i, j in zip(_a, _b):
    if _ob[j][1] in WCLS or WORSHIP.search(_ob[j][2]): holy[i] = True
print('places that may carry a spire', int(holy.sum()))
print('footprints', len(rows))

def to_local(coords_xy, crs):
    lon, lat = rtransform(crs, 'EPSG:4326', coords_xy[:, 0].tolist(), coords_xy[:, 1].tolist())
    x, n = fwd(np.array(lon), np.array(lat)); return np.column_stack([x, n])

def ring_local(poly, crs):
    p = poly.exterior if poly.geom_type == 'Polygon' else None
    if p is None: return None
    c = to_local(np.asarray(p.coords)[:, :2], crs); return np.round(c, 2).tolist()

def base_level(hs):
    """The lowest roof level that covers a real share of the footprint: 0 when much of it is open ground (a plaza or
    parking inside the outline), else the lowest height with >= 15 % of the roof within 1.5 m of it. A tower on a podium
    then stands on the podium even when the tower covers most of the footprint."""
    if np.mean(hs < 2.0) >= 0.35: return 0.0
    hs = hs[hs >= 2.0]
    for L in np.arange(2.5, float(hs.max()) + 0.5, 0.5):
        near = np.abs(hs - L) < 1.5
        if near.mean() >= 0.15: return float(np.percentile(hs[near], 75))
    return float(np.percentile(hs, 40))

def tiers(nd, inside, tf, crs, base_h, depth, out_parts, out_spires, mask_all):
    """Find parts rising above base_h within `inside`; recurse into each. Returns pixels that belong to some taller part."""
    taken = np.zeros_like(inside)
    if depth >= LEVELS: return taken
    thr = base_h + max(MIN_TIER_STEP, MIN_TIER_FRAC * base_h)
    up = inside & (nd > thr)
    up = ndimage.binary_opening(up, iterations=1)          # a parapet or a 1 m edge is not a part
    if up.sum() < MIN_TIER_AREA or up.sum() > 0.9 * inside.sum(): return taken
    lab, n = ndimage.label(up)
    for k in range(1, n + 1):
        m = lab == k
        if m.sum() < MIN_TIER_AREA: continue
        h = float(np.percentile(nd[m], 75))
        polys = [shapely.geometry.shape(g) for g, v in rshapes(m.astype('u1'), mask=m, transform=tf) if v == 1]
        if not polys: continue
        p = shapely.union_all(polys).buffer(0.6).buffer(-0.6).simplify(0.8)
        for q in shapely.get_parts(p):
            if q.geom_type == 'Polygon' and q.area >= MIN_TIER_AREA:
                r = ring_local(q, crs)
                if r: out_parts.append([r, round(h, 1)])
        tiers(nd, m, tf, crs, h, depth + 1, out_parts, out_spires, mask_all)
        taken |= m
    return taken

def spires(nd, inside, tf, crs, roof_at, out):
    """Narrow peaks well above the roof under them."""
    peaks = inside & (nd > roof_at + SPIRE_RISE)
    if not peaks.any(): return
    lab, n = ndimage.label(ndimage.binary_dilation(peaks, iterations=1) & inside)
    for k in range(1, n + 1):
        m = lab == k; top = float(nd[m].max()); base = float(np.median(roof_at[m])) if np.ndim(roof_at) else float(roof_at)
        if top - base < SPIRE_RISE: continue
        half = m & (nd > base + (top - base) * 0.5)
        a = half.sum()
        if a < SPIRE_MIN_AREA or a > SPIRE_MAX_AREA: continue
        foot = m & (nd > base + 1.5)
        rr, cc = np.nonzero(half); w = nd[rr, cc] - base
        cr, ccen = float((rr * w).sum() / w.sum()), float((cc * w).sum() / w.sum())
        x, y = rasterio.transform.xy(tf, cr, ccen)
        (lx, ln), = to_local(np.array([[x, y]]), crs)
        rad = max(1.2, float(np.sqrt(max(foot.sum(), a * 2) / np.pi)))
        out.append([round(float(lx), 2), round(float(ln), 2), round(rad, 2), round(base, 1), round(top, 1)])

result = {}; done = np.zeros(len(rows), bool); stats = dict(single=0, tiered=0, spires=0, ground=0)
for name, dsm_p, dtm_p in SURVEYS:
    if not (os.path.exists(dsm_p) and os.path.exists(dtm_p)): print('missing', name); continue
    with rasterio.open(dsm_p) as ds, rasterio.open(dtm_p) as dt:
        crs = ds.crs
        todo = np.where(~done)[0]
        xs, ys = rtransform('EPSG:4326', crs, cent[todo, 0].tolist(), cent[todo, 1].tolist())
        keys = np.floor(np.column_stack([xs, ys]) / 1000.0).astype(int)
        order = np.lexsort((keys[:, 1], keys[:, 0])); keys, todo_o = keys[order], todo[order]
        splits = np.flatnonzero(np.any(np.diff(keys, axis=0), axis=1)) + 1
        for grp in np.split(np.arange(len(todo_o)), splits):
            ids = todo_o[grp]; polys = []
            for i in ids:
                c = shapely.get_coordinates(geo[i]); px, py = rtransform('EPSG:4326', crs, c[:, 0].tolist(), c[:, 1].tolist())
                polys.append(shapely.set_coordinates(geo[i], np.column_stack([px, py])))
            b = shapely.total_bounds(np.array(polys, dtype=object))
            if not np.all(np.isfinite(b)): continue
            w = from_bounds(*b, ds.transform).round_offsets(op='floor').round_lengths(op='ceil'); w = Window(w.col_off - 2, w.row_off - 2, w.width + 4, w.height + 4)
            s = ds.read(1, window=w, boundless=True, masked=True).astype('f4'); t = dt.read(1, window=w, boundless=True, masked=True).astype('f4')
            ok = ~(np.ma.getmaskarray(s) | np.ma.getmaskarray(t)); nd = np.where(ok, s.filled(0) - t.filled(0), 0).astype('f4')
            tf = ds.window_transform(w)
            shp = [(p.buffer(-1.0), k + 1) for k, p in enumerate(polys) if p.area >= 12 and not p.buffer(-1.0).is_empty]
            if not shp: continue
            lab = rasterize(shp, out_shape=nd.shape, transform=tf, fill=0, dtype='int32')
            objs = ndimage.find_objects(lab)
            for k, sl in enumerate(objs):
                if sl is None: continue
                i = ids[k]; sl = (slice(max(0, sl[0].start - 1), sl[0].stop + 1), slice(max(0, sl[1].start - 1), sl[1].stop + 1))
                inside = (lab[sl] == k + 1); have = inside & ok[sl]
                if have.sum() < max(6, 0.5 * polys[k].buffer(-1.0).area): continue     # survey has no data here
                done[i] = True
                v = nd[sl]; H = float(np.percentile(v[have], 90))
                if H < GROUND: stats['ground'] += 1; continue
                stf = rasterio.windows.transform(Window(sl[1].start, sl[0].start, sl[1].stop - sl[1].start, sl[0].stop - sl[0].start), tf)
                rec = {'h': round(H, 1)}
                # flat or pitched, from how the roof's heights spread: a flat roof sits mostly within 0.4 m of one height
                # (a tree or a rooftop unit over part of it does not change that); a pitched one ramps from eaves to ridge
                core = ndimage.binary_erosion(have, iterations=1)
                rv = v[core] if core.sum() >= 12 else v[have]
                rise = float(np.percentile(rv, 95) - np.percentile(rv, 10))
                sm = ndimage.uniform_filter(v, 3); gy, gx = np.gradient(sm); sl = np.hypot(gx, gy)
                inner = ndimage.binary_erosion(have, iterations=2)
                slope = float(np.median(sl[inner])) if inner.sum() >= 8 else float(np.median(sl[core])) if core.sum() >= 4 else float('nan')
                rec['slope'] = round(slope, 3)
                rec['roof'] = 'flat' if slope < SLOPE_FLAT else 'pitched' if (slope > SLOPE_PITCH and rise >= 0.8) else 'unsure'
                if rec['roof'] != 'flat': rec['rise'] = round(min(rise, 6.0), 1)
                area = float(have.sum())
                if area >= 150 and H >= 8:
                    body = base_level(v[have]); parts, sp = [], []
                    taken = tiers(v, have, stf, crs, body, 0, parts, sp, have)
                    rest = have & ~taken
                    rec['h'] = round(float(np.percentile(v[rest], 75)) if rest.sum() > 0.1 * area else body, 1)
                    if parts: rec['parts'] = parts; stats['tiered'] += 1
                    # the roof each pixel stands on: the body, or the highest part over it
                    roof = np.full(v.shape, rec['h'], 'f4')
                    if parts:
                        # the roof under each part: its own 75th percentile
                        pr = np.zeros(v.shape, 'f4')
                        lab2, _ = ndimage.label(taken)
                        for kk in range(1, lab2.max() + 1):
                            mm = lab2 == kk; pr[mm] = np.percentile(v[mm], 75)
                        roof = np.where(taken, pr, roof)
                        # a tower's own edge (trimmed from the part) is not a spire: its roof reaches 6 m past it
                        roof = np.maximum(roof, ndimage.grey_dilation(np.where(taken, pr, 0).astype('f4'), size=13))
                    if holy[i]: spires(v, have, stf, crs, roof, sp)
                    if _re.search('legislative', rows[i][3], _re.I): sp = [q for q in sp if q[3] > rec['h'] + 1]   # its dome's top only
                    if sp: rec['spires'] = sp; stats['spires'] += len(sp)
                else:
                    sp = []
                    if holy[i]: spires(v, have, stf, crs, np.full(v.shape, float(np.percentile(v[have], 50)), 'f4'), sp)
                    if sp: rec['spires'] = sp; stats['spires'] += len(sp)
                    stats['single'] += 1
                result[rows[i][0]] = rec
        print(name, 'done', int(done.sum()), stats)

pickle.dump(result, open(f'{G}/lidar/shapes.pkl', 'wb'))
print('shapes', len(result), stats)
