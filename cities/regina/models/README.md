# Landmark models

Hand-made 3D models that replace a building's LiDAR shape in the bake. `models.json` lists each file, the building it
stands in for (Overture name), the height of its print base (`base`, model units; or `groundObject`: a 3MF object whose height under the model is the ground) and the height below which geometry is
the print's base plate or lettering (`dropBelow`). `cities/regina/bake/models.py` fits each one to the building's real
footprint and LiDAR heights (scale, rotation, position) and writes it into the bake's shapes.

Only models whose licence allows public display and sharing belong here.

- `saskatchewan-legislative-building.stl`: made with TerraPrinter (https://terraprinter.com). TerraPrinter licence:
  "free to use, share and sell, for any purpose", including its landmark models; the data credit is kept
  (© OpenStreetMap contributors, ODbL; open elevation data). Credit requested: "Made with TerraPrinter (terraprinter.com)".
  The building (1912) is long out of copyright.

- `mosaic-stadium.3mf`: a Mini Skyline (https://miniskyline.com) export; only its object "Landmark - Mosaic Stadium" is used.
  Mini Skyline's landmark models are written by AI from public references, and its Output licence grants its own rights to
  use, modify, display and distribute. Its caution ("keep prints for your own use") concerns the building's own design
  rights (the architects'), name and marks, which Mini Skyline does not grant; the owner judged a non-commercial map depiction
  acceptable (2026-12-21), the same footing as the LiDAR model it replaces. The file keeps Mini Skyline's attribution and
  source notices (Metadata/), which must travel with it. Data credit: © OpenStreetMap contributors (ODbL), Overture Maps.
