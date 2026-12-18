"""
Building heights measured by LiDAR, compared with what the map uses.

For every Overture footprint in the frame: the height the bake would give it (Overture height, else OpenStreetMap height or
floors, else "estimated"), and the height LiDAR measured over it (90th percentile of surface minus ground, inside the
footprint shrunk by 1 m so walls and trees at the edge don't count). The 2023 Regina South survey is used where it has
data, the City's 2017 survey elsewhere. Both are NRCan HRDEM, Open Government Licence - Canada.

  python lidar_heights.py <G> <out.csv>      G = .geo/regina (needs overture/building.parquet, osm/layers.pkl, lidar/*.tif)

Writes one row per footprint, and prints a summary. Nothing in the map changes; this is the audit.
"""
import csv, os, pickle, re, sys
import duckdb, numpy as np, rasterio, shapely
from rasterio.features import rasterize
from rasterio.warp import transform as rtransform
from rasterio.windows import from_bounds

G, OUT = sys.argv[1], sys.argv[2]
SURVEYS = [('2023', f'{G}/lidar/r2023-dsm.tif', f'{G}/lidar/r2023-dtm.tif'), ('2017', f'{G}/lidar/r2017-dsm.tif', f'{G}/lidar/r2017-dtm.tif')]
FLOOR_M = 3.2

con = duckdb.connect()
rows = con.execute(f"select id, name, class, height, num_floors, wkb from '{G}/overture/building.parquet'").fetchall()
geo = shapely.from_wkb([bytes(r[5]) for r in rows])
cent = shapely.get_coordinates(shapely.centroid(geo))
print('footprints', len(rows))

# OpenStreetMap heights and floors, by footprint (layers.pkl is in the bake's local metres; match through its own frame)
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '../../../tools/bake'))
from geo import fwd  # noqa: E402  lon/lat -> local metres, as the bake uses
L = pickle.load(open(f'{G}/osm/layers.pkl', 'rb'))
def num(s):
    m = re.search(r'[\d.]+', str(s or '')); return float(m.group(0)) if m else None
OB = [(g, num(ht), num(lv)) for g, _, _, ht, lv, _ in L.get('osm_building', [])]
otree = shapely.STRtree([g for g, _, _ in OB])
loc = shapely.transform(geo, lambda c: np.column_stack(fwd(c[:, 0], c[:, 1])))
osm_h = np.full(len(rows), np.nan); osm_fl = np.full(len(rows), np.nan)
a, b = otree.query(loc, predicate='intersects')
for i, j in zip(a, b):
    _, h, fl = OB[j]
    if h and not (osm_h[i] >= h): osm_h[i] = h
    if fl and not (osm_fl[i] >= fl): osm_fl[i] = fl

measured = np.full(len(rows), np.nan); survey = [''] * len(rows); npx = np.zeros(len(rows), int)
for name, dsm_p, dtm_p in SURVEYS:
    if not (os.path.exists(dsm_p) and os.path.exists(dtm_p)): print('missing', name); continue
    with rasterio.open(dsm_p) as ds, rasterio.open(dtm_p) as dt:
        assert ds.crs == dt.crs and ds.transform == dt.transform, 'DSM and DTM grids differ'
        todo = np.where(np.isnan(measured))[0]
        xs, ys = rtransform('EPSG:4326', ds.crs, cent[todo, 0].tolist(), cent[todo, 1].tolist())
        xs, ys = np.array(xs), np.array(ys)
        prj = {}
        BLK = 1000.0
        keys = np.floor(np.column_stack([xs, ys]) / BLK).astype(int)
        order = np.lexsort((keys[:, 1], keys[:, 0])); keys, todo_o = keys[order], todo[order]
        splits = np.flatnonzero(np.any(np.diff(keys, axis=0), axis=1)) + 1
        for grp in np.split(np.arange(len(todo_o)), splits):
            ids = todo_o[grp]
            polys = []
            for i in ids:
                c = shapely.get_coordinates(geo[i]); px, py = rtransform('EPSG:4326', ds.crs, c[:, 0].tolist(), c[:, 1].tolist())
                p = shapely.set_coordinates(geo[i], np.column_stack([px, py])).buffer(-1.0)
                polys.append(p)
            bounds = shapely.total_bounds(np.array(polys, dtype=object))
            if not np.all(np.isfinite(bounds)): continue
            w = from_bounds(*bounds, ds.transform).round_offsets(op='floor').round_lengths(op='ceil')
            w = rasterio.windows.Window(w.col_off - 1, w.row_off - 1, w.width + 2, w.height + 2)
            s = ds.read(1, window=w, boundless=True, masked=True).astype('f4'); t = dt.read(1, window=w, boundless=True, masked=True).astype('f4')
            ok = ~(np.ma.getmaskarray(s) | np.ma.getmaskarray(t)); nd = (s.filled(0) - t.filled(0))
            shapes = [(p, k + 1) for k, p in enumerate(polys) if not p.is_empty and p.area >= 12]
            if not shapes: continue
            lab = rasterize(shapes, out_shape=nd.shape, transform=ds.window_transform(w), fill=0, dtype='int32')
            m = (lab > 0) & ok
            if not m.any(): continue
            L_, V = lab[m], nd[m]; o = np.argsort(L_, kind='stable'); L_, V = L_[o], V[o]
            u, start, cnt = np.unique(L_, return_index=True, return_counts=True)
            for k, s0, n in zip(u, start, cnt):
                i = ids[k - 1]; area_px = polys[k - 1].area
                if n < max(6, 0.5 * area_px): continue          # survey has no data over most of it
                measured[i] = float(np.percentile(V[s0:s0 + n], 90)); survey[i] = name; npx[i] = n
        print(name, 'measured so far', int(np.isfinite(measured).sum()))

def model_h(i):
    h, fl = rows[i][3], rows[i][4]
    if h and h > 2: return h, 'overture height'
    if np.isfinite(osm_h[i]): return osm_h[i], 'osm height'
    f = fl or (osm_fl[i] if np.isfinite(osm_fl[i]) else None)
    if f: return f * FLOOR_M + 1.2, 'floors'
    return None, 'estimated'

with open(OUT, 'w', newline='') as f:
    w = csv.writer(f)
    w.writerow(['overture_id', 'name', 'class', 'lon', 'lat', 'model_height_m', 'model_source', 'overture_height_m', 'floors_overture', 'osm_height_m', 'floors_osm', 'lidar_height_m', 'lidar_survey', 'lidar_pixels', 'diff_m', 'ratio'])
    stats = {}
    for i, r in enumerate(rows):
        mh, src = model_h(i); lh = measured[i]
        d = (mh - lh) if (mh is not None and np.isfinite(lh)) else None
        ratio = (mh / lh) if (d is not None and lh > 2) else None
        w.writerow([r[0], r[1] or '', r[2] or '', f'{cent[i,0]:.6f}', f'{cent[i,1]:.6f}', f'{mh:.1f}' if mh is not None else '', src,
                    f'{r[3]:.1f}' if r[3] else '', r[4] or '', f'{osm_h[i]:.1f}' if np.isfinite(osm_h[i]) else '', int(osm_fl[i]) if np.isfinite(osm_fl[i]) else '',
                    f'{lh:.1f}' if np.isfinite(lh) else '', survey[i], npx[i] or '', f'{d:.1f}' if d is not None else '', f'{ratio:.2f}' if ratio is not None else ''])
        if d is not None and lh > 2:
            s = stats.setdefault(src, []); s.append((d, lh))
print('\nby where the model height comes from (buildings LiDAR measured over 2 m):')
for src, v in stats.items():
    d = np.array([x for x, _ in v]); l = np.array([y for _, y in v])
    print(f'  {src:16s} n={len(d):6d}  median diff {np.median(d):+5.1f} m   |diff|>5 m: {np.mean(np.abs(d) > 5):5.1%}   of those >20 m tall, within 20%: '
          f'{np.mean(np.abs(d[l > 20]) / l[l > 20] < .2) if (l > 20).any() else float("nan"):5.1%}')
