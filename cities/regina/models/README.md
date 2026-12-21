# Landmark models

Hand-made 3D models that replace a building's LiDAR shape in the bake. `models.json` lists each file, the building it
stands in for (Overture name), the height of its print base (`base`, model units) and the height below which geometry is
the print's base plate or lettering (`dropBelow`). `cities/regina/bake/models.py` fits each one to the building's real
footprint and LiDAR heights (scale, rotation, position) and writes it into the bake's shapes.

Only models whose licence allows public display and sharing belong here.

- `saskatchewan-legislative-building.stl`: made with TerraPrinter (https://terraprinter.com). TerraPrinter licence:
  "free to use, share and sell, for any purpose", including its landmark models; the data credit is kept
  (© OpenStreetMap contributors, ODbL; open elevation data). Credit requested: "Made with TerraPrinter (terraprinter.com)".
  The building (1912) is long out of copyright.

Not here, by licence: Mini Skyline's Mosaic Stadium (its export says the design may be protected: prints for own use only,
"don't sell or share them, or the file, without the rights holder's permission").
