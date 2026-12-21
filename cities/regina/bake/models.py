"""
Put hand-made landmark models (cities/regina/models/models.json) in place of a building's LiDAR shape.

Each model (binary STL, print units) loses its print base and lettering, then is fitted to the real building: rotation
and scale by matching the model's top surface against LiDAR heights over the footprint (NRCan HRDEM), position by the
footprint's centre. Uniform scale only, no mirroring, so the model is not distorted. The fit is printed for checking.

Writes 'mesh' (same form as lidar_detail.py) into <G>/lidar/shapes.pkl for the building.

  CITY=regina python models.py <G>          (after lidar_shapes.py and lidar_detail.py)
"""
import json, os, pickle, sys
import duckdb, numpy as np, rasterio, shapely
from rasterio.warp import transform as rtransform
from scipy import ndimage

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '../../../tools/bake'))
from geo import CITY_DIR, fwd, inv  # noqa: E402

G = sys.argv[1]
MD = os.path.join(CITY_DIR, 'models')
CFG = json.load(open(os.path.join(MD, 'models.json')))
S = pickle.load(open(f'{G}/lidar/shapes.pkl', 'rb'))
con = duckdb.connect()

def stl(path):
    b = open(path, 'rb').read(); n = int.from_bytes(b[80:84], 'little')
    if len(b) != 84 + 50 * n: raise ValueError(f'{path}: not a binary STL')
    return np.frombuffer(b, np.dtype([('n', '<f4', 3), ('v', '<f4', (3, 3)), ('a', '<u2')]), count=n, offset=84)['v'].astype('f8')

def top_surface(T, cell=1.0):
    """Highest point of the model in each cell, sampled over the triangles."""
    A, B, C = T[:, 0], T[:, 1], T[:, 2]; area = 0.5 * np.linalg.norm(np.cross(B - A, C - A), axis=1)
    m = np.maximum(1, np.ceil(area * 4 / cell ** 2)).astype(int); idx = np.repeat(np.arange(len(T)), m)
    r = np.random.default_rng(0); u, v = r.random(len(idx)), r.random(len(idx)); f = u + v > 1; u[f], v[f] = 1 - u[f], 1 - v[f]
    P = np.vstack([A[idx] + (B[idx] - A[idx]) * u[:, None] + (C[idx] - A[idx]) * v[:, None], T.reshape(-1, 3)])
    k = np.floor(P[:, :2] / cell).astype(int); key, invk = np.unique(k, axis=0, return_inverse=True)
    z = np.full(len(key), -1e9); np.maximum.at(z, invk, P[:, 2]); return (key + 0.5) * cell, z

def lidar_sampler(poly_local, pad=30.0):
    """Surface-minus-ground heights around the building on a 1 m local grid, from the survey that covers it."""
    x0, n0, x1, n1 = poly_local.buffer(pad).bounds
    gx, gn = np.meshgrid(np.arange(x0, x1, 1.0), np.arange(n0, n1, 1.0)); lon, lat = inv(gx.ravel(), gn.ravel())
    for sv in ('2023', '2017'):
        p = f'{G}/lidar/r{sv}-dsm.tif'
        if not os.path.exists(p): continue
        with rasterio.open(p) as ds, rasterio.open(p.replace('-dsm', '-dtm')) as dt:
            X, Y = rtransform('EPSG:4326', ds.crs, lon.tolist(), lat.tolist())
            s = np.array([v[0] for v in ds.sample(zip(X, Y))], 'f8'); t = np.array([v[0] for v in dt.sample(zip(X, Y))], 'f8')
        bad = (s < -1000) | (t < -1000)
        if bad.mean() > 0.2: continue
        h = np.where(bad, 0, s - t).reshape(gx.shape)
        h = ndimage.median_filter(ndimage.grey_opening(h, size=3), size=3)
        return (x0, n0), h, sv
    raise RuntimeError('no survey covers the building')

for m in CFG['models']:
    row = con.execute(f"select id, wkb from '{G}/overture/building.parquet' where name = ?", [m['building']]).fetchone()
    if not row: print('no building named', m['building']); continue
    oid, wkb = row
    poly = shapely.transform(shapely.from_wkb(bytes(wkb)), lambda c: np.column_stack(fwd(c[:, 0], c[:, 1])))
    T = stl(os.path.join(MD, m['file']))
    T = T[T[:, :, 2].max(1) > m['dropBelow']]                      # the print's base plate and its lettering
    T[:, :, 2] -= m['base']
    xy, z = top_surface(T); keep = z > 0.5; xy, z = xy[keep], z[keep]
    c0 = xy.mean(0); xy = xy - c0; T[:, :, :2] -= c0
    (lx0, ln0), H, sv = lidar_sampler(poly)
    cen = np.asarray(poly.centroid.coords[0])
    # first guess of scale: the model's long side against the footprint's
    rr = shapely.minimum_rotated_rectangle(poly); cc = np.asarray(rr.exterior.coords)[:4]; fl = max(np.hypot(*(cc[1] - cc[0])), np.hypot(*(cc[2] - cc[1])))
    ml = max(np.ptp(xy[:, 0]), np.ptp(xy[:, 1]))
    best = None
    for s in np.linspace(0.85, 1.15, 31) * fl / ml:
        for a in np.radians(np.arange(0, 360, 1.0)):
            R = np.array([[np.cos(a), -np.sin(a)], [np.sin(a), np.cos(a)]])
            p = xy @ R.T * s + cen
            i = np.clip(((p[:, 1] - ln0)).astype(int), 0, H.shape[0] - 1); j = np.clip(((p[:, 0] - lx0)).astype(int), 0, H.shape[1] - 1)
            err = np.mean(np.abs(H[i, j] - z * s))
            if best is None or err < best[0]: best = (err, s, a)
    err, s, a = best
    # refine
    for s2 in np.linspace(s * 0.98, s * 1.02, 9):
        for a2 in a + np.radians(np.linspace(-1, 1, 11)):
            R = np.array([[np.cos(a2), -np.sin(a2)], [np.sin(a2), np.cos(a2)]]); p = xy @ R.T * s2 + cen
            i = np.clip(((p[:, 1] - ln0)).astype(int), 0, H.shape[0] - 1); j = np.clip(((p[:, 0] - lx0)).astype(int), 0, H.shape[1] - 1)
            e = np.mean(np.abs(H[i, j] - z * s2))
            if e < err: err, s, a = e, s2, a2
    R = np.array([[np.cos(a), -np.sin(a)], [np.sin(a), np.cos(a)]])
    V = T.reshape(-1, 3).copy(); V[:, :2] = V[:, :2] @ R.T * s + cen; V[:, 2] *= s
    V = np.round(V, 2); uniq, I = np.unique(V, axis=0, return_inverse=True)
    S.setdefault(oid, {'h': float(uniq[:, 2].max())})['mesh'] = {'v': uniq.astype('f4'), 'i': I.reshape(-1, 3).astype('i4'), 'top': round(float(uniq[:, 2].max()), 1), 'name': m['building'], 'credit': m['credit']}
    print(f"{m['building']}: survey {sv}, scale {s:.3f} m per unit, rotation {np.degrees(a) % 360:.1f} deg, mean height error {err:.2f} m, "
          f"top {uniq[:, 2].max():.1f} m, {len(uniq)} vertices, {len(I) // 3} triangles")
pickle.dump(S, open(f'{G}/lidar/shapes.pkl', 'wb'))
