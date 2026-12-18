"""Fetch the LiDAR the height audit reads: NRCan HRDEM, Open Government Licence - Canada.
The City's 2017 survey is downloaded whole (about 1.5 GB); the 2023 Regina South survey covers half the province, so only
the city frame is copied, in strips so memory stays small.   python lidar_fetch.py <G>"""
import os, subprocess, sys
import rasterio
from rasterio.windows import Window, from_bounds
from rasterio.warp import transform_bounds
G = sys.argv[1]; D = f'{G}/lidar'; os.makedirs(D, exist_ok=True)
S3 = 'https://canelevation-dem.s3.ca-central-1.amazonaws.com/hrdem-lidar'
B = (-104.7882, 50.3373, -104.4496, 50.5531)
for k in ('dsm', 'dtm'):
    out = f'{D}/r2017-{k}.tif'
    if not os.path.exists(out): subprocess.run(['curl', '-fSL', '--retry', '3', '-o', out + '.part', f'{S3}/VILLE_REGINA-VILLE_REGINA-1m-{k}.tif'], check=True); os.rename(out + '.part', out)
    out = f'{D}/r2023-{k}.tif'
    if os.path.exists(out): continue
    with rasterio.open(f'{S3}/SK-SCDA_ReginaSouth_UTM13_2023-1m-{k}.tif') as r:
        w = from_bounds(*transform_bounds('EPSG:4326', r.crs, *B), r.transform).round_offsets().round_lengths()
        nod = r.nodata if r.nodata is not None else -32767
        prof = r.profile | dict(driver='GTiff', width=w.width, height=w.height, transform=r.window_transform(w), nodata=nod, compress='deflate', tiled=True, blockxsize=512, blockysize=512, BIGTIFF='YES')
        with rasterio.open(out + '.part', 'w', **prof) as o:
            for y in range(0, w.height, 2048):
                h = min(2048, w.height - y)
                o.write(r.read(1, window=Window(w.col_off, w.row_off + y, w.width, h), boundless=True, fill_value=nod), 1, window=Window(0, y, w.width, h))
        os.rename(out + '.part', out); print(k, w.width, w.height, r.crs)
