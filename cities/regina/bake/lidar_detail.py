"""
Detailed models of landmark buildings, from LiDAR: the roof as a surface, not a block.

For each building chosen in bake.json "detail" (regexes on names; ids for unnamed ones) and every building 40 m or taller,
the roof is a triangulated surface of surface-minus-ground heights (NRCan HRDEM, OGL-Canada; grey-opened 3x3 so masts drop out, then median-smoothed), sampled
on a 1 m grid (2 m on footprints over 6000 m2) inside the real outline. Walls run down from its edges: the outline, and any
inner edge where the roof gives way to open ground (a stadium's field is left open, so the ground's own grass shows).
Sloped crowns, domes, canopies and bowls come out as measured.

Adds 'mesh' to the building's entry in <G>/lidar/shapes.pkl: {'v': [[x, n, h], ...] local metres, h above ground,
'i': [triangle indices], 'name': optional}. tools/bake/bake.py draws it in place of the block, parts and spires.

  CITY=regina python lidar_detail.py <G>          (after lidar_shapes.py)
"""
import json, os, pickle, re, sys
import duckdb, numpy as np, rasterio, shapely
from rasterio.warp import transform as rtransform
from rasterio.windows import Window, from_bounds
from scipy import ndimage
from scipy.spatial import Delaunay

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '../../../tools/bake'))
from geo import CITY_DIR, fwd  # noqa: E402

G = sys.argv[1]
BAKE = json.load(open(os.path.join(CITY_DIR, 'bake.json')))
DET = BAKE.get('detail', {})
NAMES = re.compile('|'.join(DET.get('names', [])) or r'$^', re.I)
IDS = DET.get('ids', {})                       # id -> display name, for footprints Overture leaves unnamed
TALL = DET.get('tallM', 1e9)
OPEN = 1.5                                     # roof below this is open ground inside the outline
SURVEYS = [(f'{G}/lidar/r2023-dsm.tif', f'{G}/lidar/r2023-dtm.tif'), (f'{G}/lidar/r2017-dsm.tif', f'{G}/lidar/r2017-dtm.tif')]

S = pickle.load(open(f'{G}/lidar/shapes.pkl', 'rb'))
con = duckdb.connect()
rows = con.execute(f"select id, coalesce(name, ''), wkb from '{G}/overture/building.parquet'").fetchall()
pick = []
for oid, nm, wkb in rows:
    s = S.get(oid)
    top = max([s['h']] + [p[1] for p in s.get('parts', [])]) if s else 0
    if oid in IDS or (nm and NAMES.search(nm)) or top >= TALL: pick.append((oid, nm or IDS.get(oid, ''), wkb))
print('landmarks', len(pick))

def local(xy, crs):
    lon, lat = rtransform(crs, 'EPSG:4326', xy[:, 0].tolist(), xy[:, 1].tolist())
    x, n = fwd(np.array(lon), np.array(lat)); return np.column_stack([x, n])

def densify(ring, step):
    c = np.asarray(ring.coords)[:, :2]; out = []
    for a, b in zip(c[:-1], c[1:]):
        k = max(1, int(np.ceil(np.hypot(*(b - a)) / step)))
        out += [a + (b - a) * t for t in np.arange(k) / k]
    return np.array(out)

def planes(nd, flat=0.12):
    """Flat parts of a roof become clean planes: each connected patch that is nearly level (slope under `flat`) and within
    the same metre band takes its median height. Sloped parts (domes, crowns, canopies) keep their measured surface."""
    gy, gx = np.gradient(ndimage.uniform_filter(nd, 3)); lv = np.hypot(gx, gy) < flat
    band = np.round(nd).astype(int); out = nd.copy()
    lab, n = ndimage.label(lv)
    if not n: return out
    key = lab.astype(np.int64) * 4096 + (band - band.min())
    k = key[lv]; v = nd[lv]; o = np.argsort(k, kind='stable'); k, v = k[o], v[o]
    u, st, cnt = np.unique(k, return_index=True, return_counts=True)
    med = np.array([np.median(v[a:a + c]) for a, c in zip(st, cnt)], 'f4')
    out[lv] = med[np.searchsorted(u, key[lv])]
    return out

def drop_islands(tri, P, min_area):
    """Pieces of roof under min_area square metres (a fragment at a stadium's rim) are left out."""
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components
    e = np.concatenate([tri[:, [0, 1]], tri[:, [1, 2]], tri[:, [2, 0]]]); t = np.tile(np.arange(len(tri)), 3)
    key = np.sort(e, 1); _, inv_e = np.unique(key, axis=0, return_inverse=True)
    o = np.argsort(inv_e); ie, it = inv_e[o], t[o]; same = ie[1:] == ie[:-1]
    A = coo_matrix((np.ones(same.sum()), (it[:-1][same], it[1:][same])), shape=(len(tri), len(tri)))
    n, lab = connected_components(A, directed=False)
    a, b, c = P[tri[:, 0]], P[tri[:, 1]], P[tri[:, 2]]
    area = 0.5 * np.abs((b[:, 0] - a[:, 0]) * (c[:, 1] - a[:, 1]) - (b[:, 1] - a[:, 1]) * (c[:, 0] - a[:, 0]))
    keep = np.bincount(lab, area, n) >= min_area
    return tri[keep[lab]]

srcs = [(rasterio.open(a), rasterio.open(b)) for a, b in SURVEYS if os.path.exists(a)]
done = 0
for oid, nm, wkb in pick:
    g = shapely.from_wkb(bytes(wkb))
    for ds, dt in srcs:
        c = shapely.get_coordinates(g); px, py = rtransform('EPSG:4326', ds.crs, c[:, 0].tolist(), c[:, 1].tolist())
        poly = shapely.set_coordinates(g, np.column_stack([px, py])).buffer(0)
        if poly.geom_type == 'MultiPolygon': poly = max(poly.geoms, key=lambda q: q.area)
        w = from_bounds(*poly.buffer(4).bounds, ds.transform).round_offsets(op='floor').round_lengths(op='ceil')
        s = ds.read(1, window=w, boundless=True, masked=True).astype('f4'); t = dt.read(1, window=w, boundless=True, masked=True).astype('f4')
        ok = ~(np.ma.getmaskarray(s) | np.ma.getmaskarray(t))
        rr_, cc_ = np.indices(s.shape); xs_, ys_ = ds.window_transform(w) * (cc_ + 0.5, rr_ + 0.5)
        inside = shapely.contains_xy(poly, xs_, ys_)
        if (ok & inside).sum() < 0.8 * inside.sum(): continue          # this survey has a hole here: try the next
        # masts, antennas and flagpoles (under about 3 m across) are opened away; crowns, domes and canopies stay
        nd = ndimage.median_filter(ndimage.grey_opening(np.where(ok, s.filled(0) - t.filled(0), 0).astype('f4'), size=3), size=5)
        nd = planes(nd)
        roof = ndimage.binary_opening(nd >= OPEN, iterations=2); roof = ndimage.binary_fill_holes(roof) & (nd >= OPEN) | ndimage.binary_closing(roof, iterations=1)
        tf = ds.window_transform(w); inv = ~tf
        def z_at(xy):
            cc, rr = inv * (xy[:, 0], xy[:, 1])
            return ndimage.map_coordinates(nd, [rr - 0.5, cc - 0.5], order=1, mode='nearest')
        step = 1.0 if poly.area < 6000 else 2.0
        inner = poly.buffer(-step * 0.6)
        x0, y0, x1, y1 = poly.bounds
        gx, gy = np.meshgrid(np.arange(x0 + step / 2, x1, step), np.arange(y0 + step / 2, y1, step))
        gp = np.column_stack([gx.ravel(), gy.ravel()]); gp = gp[shapely.contains_xy(inner, gp[:, 0], gp[:, 1])]
        rings = [poly.exterior] + list(poly.interiors)
        bp = np.vstack([densify(r, step) for r in rings])
        # an edge point takes the height found a little inside, where the survey is not half ground
        ib = poly.buffer(-1.5); ibr = ib.exterior if ib.geom_type == 'Polygon' and not ib.is_empty else None
        bz_pts = np.array([np.asarray(ibr.interpolate(ibr.project(shapely.Point(p))).coords[0]) if ibr is not None else p for p in bp])
        P = np.vstack([bp, gp]); Z = np.concatenate([z_at(bz_pts), z_at(gp)])
        if len(P) < 4: break
        tri = Delaunay(P).simplices
        cen = P[tri].mean(1); tri = tri[shapely.contains_xy(poly, cen[:, 0], cen[:, 1])]
        cen = P[tri].mean(1); cc0, rr0 = inv * (cen[:, 0], cen[:, 1])
        rr0 = np.clip(rr0.astype(int), 0, roof.shape[0] - 1); cc0 = np.clip(cc0.astype(int), 0, roof.shape[1] - 1)
        tri = tri[roof[rr0, cc0]]                                         # open ground inside the outline stays open
        tri = drop_islands(tri, P, 100.0)
        if not len(tri): break
        # roof faces up (counter-clockwise from above)
        a, b, c_ = P[tri[:, 0]], P[tri[:, 1]], P[tri[:, 2]]
        cw = ((b[:, 0] - a[:, 0]) * (c_[:, 1] - a[:, 1]) - (b[:, 1] - a[:, 1]) * (c_[:, 0] - a[:, 0])) < 0
        tri[cw] = tri[cw][:, ::-1]
        # walls on the roof's free edges (each runs with the roof on its left)
        e = np.concatenate([tri[:, [0, 1]], tri[:, [1, 2]], tri[:, [2, 0]]])
        key = np.sort(e, 1); u, inv_i, cnt = np.unique(key, axis=0, return_inverse=True, return_counts=True)
        free = e[cnt[inv_i] == 1]
        L = local(P, ds.crs); n = len(P)
        V = np.vstack([np.column_stack([L, np.maximum(Z, 0)]), np.column_stack([L, np.full(n, -4.0)])])
        W = []
        for i, j in free: W += [[i + n, j + n, i], [j + n, j, i]]
        I = np.vstack([tri, np.array(W, int).reshape(-1, 3)]) if W else tri
        # keep only vertices used
        used = np.unique(I); remap = -np.ones(len(V), int); remap[used] = np.arange(len(used))
        rec = S.setdefault(oid, {'h': float(Z.max())})
        rec['mesh'] = {'v': np.round(V[used], 2).astype('f4'), 'i': remap[I].astype('i4'), 'top': round(float(Z.max()), 1)}
        if nm: rec['mesh']['name'] = nm
        done += 1
        print(f'{nm or oid[:8]:40s} step {step:.0f} m  {len(used):6d} vertices {len(I):6d} triangles  top {Z.max():.1f} m')
        break
pickle.dump(S, open(f'{G}/lidar/shapes.pkl', 'wb'))
print('detailed', done)
