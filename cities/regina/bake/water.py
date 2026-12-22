"""
Open water people use in summer (rowing, paddling): named lakes from the bake's OpenStreetMap layers, written as
<OUT>/water.json in the bake's local metres (simplified 2 m). Only Wascana Lake for now (Regina Rowing Club's water).

  CITY=regina python water.py <G> <OUT>
"""
import json, pickle, sys
import shapely
G, OUT = sys.argv[1], sys.argv[2]
L = pickle.load(open(f'{G}/osm/layers.pkl', 'rb'))
out = []
for g, kind, name, *_ in L['water']:
    if kind == 'lake' and name in ('Wascana Lake',):
        p = max(shapely.get_parts(g), key=lambda q: q.area).simplify(2)
        out.append({'name': name, 'ring': [[round(x, 1), round(y, 1)] for x, y in p.exterior.coords], 'area_m2': round(p.area)})
json.dump({'lakes': out}, open(f'{OUT}/water.json', 'w'), separators=(',', ':'))
print([(o['name'], o['area_m2'], len(o['ring'])) for o in out])
