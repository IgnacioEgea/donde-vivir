"""Prepara los Mapas Estratégicos de Ruido del MITECO para la Comunidad de Madrid.

La web del MITECO pide resolver un reto anti-robots para descargar los ZIP, así
que se bajan a mano (una vez) desde
https://www.miteco.gob.es/es/cartografia-y-sig/ide/descargas/calidad-y-evaluacion-ambiental/mer.html
los cuatro shapefiles Lden: aglomeraciones, carreteras, líneas ferroviarias y
aeropuertos.

Uso:
    python pipeline/prepare_ruido_mer.py CARPETA_CON_LOS_ZIP

Recorta cada mapa a la Comunidad de Madrid, se queda con las zonas de 65 dB o
más, las une y escribe data/external/ruido_mer_cm.geojson (versionado, pequeño).
"""

from __future__ import annotations

import sys
import tempfile
import zipfile
from pathlib import Path

import geopandas as gpd
import pandas as pd

sys.path.insert(0, str(Path(__file__).parent))
from indicators import CRS_M, _db_inferior  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
EXTERNAL = ROOT / "data" / "external"
UMBRAL = 65


def _capas(origen: Path):
    zips = sorted(origen.glob("*.zip")) if origen.is_dir() else [origen]
    for z in zips:
        with tempfile.TemporaryDirectory() as tmp:
            with zipfile.ZipFile(z) as f:
                f.extractall(tmp)
            for shp in sorted(Path(tmp).rglob("*.shp")):
                yield z.name, shp


def main(origen: Path) -> int:
    region = gpd.read_file(EXTERNAL / "secciones_cm.geojson").to_crs(CRS_M)
    limite = region.union_all().buffer(50)
    partes = []
    for nombre, shp in _capas(origen):
        crs = gpd.read_file(shp, rows=1).crs
        bbox = tuple(gpd.GeoSeries([limite], crs=CRS_M).to_crs(crs).total_bounds)
        g = gpd.read_file(shp, bbox=bbox)
        if g.empty:
            print(f"  · {nombre}/{shp.name}: nada en la Comunidad")
            continue
        cols = [c for c in g.columns if c != "geometry" and g[c].map(_db_inferior).between(30, 90).mean() > 0.8]
        if not cols:
            print(f"  ! {nombre}/{shp.name}: no encuentro la columna de dB en {list(g.columns)}")
            continue
        g = g[g[cols[0]].map(_db_inferior) >= UMBRAL].to_crs(CRS_M)
        g = g[g.geom_type.str.contains("Polygon")]
        print(f"  · {nombre}/{shp.name}: {len(g)} polígonos ≥ {UMBRAL} dB (columna {cols[0]})")
        if len(g):
            partes.append(gpd.GeoDataFrame({"fuente": [nombre]}, geometry=[g.buffer(0).union_all()], crs=CRS_M))
    if not partes:
        sys.exit("No hay ninguna zona ≥ 65 dB: revisa los ZIP")
    todo = pd.concat(partes, ignore_index=True)
    todo["geometry"] = todo.intersection(limite).simplify(5, preserve_topology=True)
    todo["db_min"] = UMBRAL
    out = EXTERNAL / "ruido_mer_cm.geojson"
    todo.to_crs(4326).to_file(out, driver="GeoJSON", COORDINATE_PRECISION=6)
    print(f"✓ {out.relative_to(ROOT)} ({out.stat().st_size / 1e6:.1f} MB)")
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    sys.exit(main(Path(sys.argv[1])))
