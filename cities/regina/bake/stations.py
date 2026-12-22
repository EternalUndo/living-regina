"""
Emergency stations for simulated responses: fire halls, ambulance bases, police stations and hospitals from the City's
emergency services layer (Regina data store places/emergency-services.geojson, UTM 13N), in the bake's local metres.
  CITY=regina python stations.py <OUT>        writes <OUT>/stations.json
"""
import json, os, sys
from rasterio.warp import transform
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '../../../tools/bake'))
from geo import fwd  # noqa: E402
OUT = sys.argv[1]
d = json.load(open(os.path.expanduser('~/regina-data/places/emergency-services.geojson')))
KIND = {'Fire Station': 'fire', 'Ambulance': 'ems', 'Police Station': 'police', 'Hospital': 'hospital'}
out = []
for f in d['features']:
    p = f['properties']; k = KIND.get(p.get('TYPE'))
    if not k: continue
    (lon,), (lat,) = transform('EPSG:26913', 'EPSG:4326', [f['geometry']['coordinates'][0]], [f['geometry']['coordinates'][1]])
    x, n = fwd(lon, lat); out.append({'kind': k, 'name': p.get('NAME', ''), 'x': round(float(x), 1), 'n': round(float(n), 1)})
json.dump({'source': 'City of Regina emergency services layer (Open Government Licence - Regina)', 'stations': out}, open(os.path.join(OUT, 'stations.json'), 'w'))
print({k: sum(1 for o in out if o['kind'] == k) for k in KIND.values()})
