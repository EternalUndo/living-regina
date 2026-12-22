#!/bin/sh
# Regina: the worldwide recipe, plus building shapes measured by LiDAR (NRCan HRDEM, OGL-Canada).
# Run through `npm run bake`. The LiDAR steps need about 1 GB of memory; delete .geo/regina/lidar/shapes.pkl to remeasure.
set -e
: "${ROOT:?run this with: npm run bake}"; cd "$ROOT"
V=$ROOT/.geo/venv-world
[ -x "$V/bin/python" ] || { uv venv -q --python 3.12 "$V"; uv pip install -q --python "$V/bin/python" -r tools/bake/requirements.txt; }
[ -s "$G/overture/building.parquet" ] || "$V/bin/python" tools/bake/fetch_overture.py "$G/overture"
[ -s "$G/osm/layers.pkl" ] || { echo "run the plain bake once first (osm extract missing)"; }
"$V/bin/python" cities/regina/bake/lidar_fetch.py "$G"
[ -s "$G/lidar/shapes.pkl" ] || { "$V/bin/python" -I cities/regina/bake/lidar_shapes.py "$G" && "$V/bin/python" -I cities/regina/bake/lidar_detail.py "$G" && "$V/bin/python" -I cities/regina/bake/models.py "$G"; }
sh tools/bake/world.sh
# street life, density and border vacuums: their own files beside the tiles (city/s, pop.json, vacuum.json, rec.json)
E=$ROOT/.geo/regina/events/.venv/bin/python
[ -x "$E" ] && "$E" -I cities/regina/bake/streets.py "$G" "$OUT"
"$V/bin/python" -I cities/regina/density/build.py "$OUT"
"$V/bin/python" -I cities/regina/bake/vacuum.py "$G" "$OUT"
[ -x "$E" ] && "$E" -I cities/regina/bake/traffic_field.py "$OUT"
"$V/bin/python" -I cities/regina/crime/rates.py "$OUT"
"$V/bin/python" -I cities/regina/bake/water.py "$G" "$OUT"
"$V/bin/python" -I cities/regina/bake/stations.py "$OUT"
[ -s "$G/halo/recreation.json" ] && cp "$G/halo/recreation.json" "$OUT/rec.json"
echo "regina extras done"
