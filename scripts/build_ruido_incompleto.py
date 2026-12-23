"""Municipios donde falta alguna autovía en el mapa de ruido de carreteras del MITECO.

El shapefile de carreteras (3.ª fase) trae las vías autonómicas, pero le faltan
muchos tramos de las del Estado (A-1, A-3, A-4, A-6…). Sin isófonas, esos tramos
cuentan como «0 % de ruido». Este script compara las isófonas con las autovías de
OpenStreetMap (teselas de OpenFreeMap) y escribe data/external/ruido_incompleto.csv;
build.py marca los municipios de esa lista y la web avisa de que su ruido es un mínimo.

Reglas:
  - Un tramo de 100 m está cubierto si tiene alguna isófona a menos de 150 m
    (en las vías cubiertas, el 99 % del eje la tiene a menos de 100 m).
  - Un municipio está incompleto si al menos el 0,5 % de su suelo residencial queda a
    menos de 200 m de autovías sin cubrir.
  - No cuentan las radiales de peaje, la AP-41 ni la M-12: por su tráfico pueden no
    llegar al mínimo que obliga a hacer mapa (3 millones de vehículos al año).

Uso (una vez, junto a prepare_ruido_mer.py):
    pip install geopandas mapbox-vector-tile
    python scripts/build_ruido_incompleto.py mer-carreteras_lden.zip [carpeta_de_teselas]
"""

from __future__ import annotations

import gzip
import json
import math
import re
import sys
import tempfile
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import geopandas as gpd
import mapbox_vector_tile as mvt
import pandas as pd
import shapely
from shapely.affinity import affine_transform
from shapely.geometry import shape

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "data" / "external" / "ruido_incompleto.csv"
CRS_M = "EPSG:25830"
Z, MUNDO = 12, 40075016.685578488
PASO, CUBIERTO, CERCA, MINIMO = 100, 150, 200, 0.5   # m, m, m, % del suelo residencial
SIN_OBLIGACION = re.compile(r"^(R-\d|AP-41|M-12$)")


def teselas(bounds, carpeta: Path) -> list[tuple[int, int, bytes]]:
    n = 2 ** Z
    tx = lambda lon: int((lon + 180) / 360 * n)
    ty = lambda lat: int((1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * n)
    x0, y0, x1, y1 = bounds
    def lee(u: str) -> bytes:
        # El servidor rechaza el User-Agent por defecto de urllib
        return urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": "geo-script/1.0"}), timeout=30).read()

    url = json.loads(lee("https://tiles.openfreemap.org/planet"))["tiles"][0]

    def baja(t):
        f = carpeta / f"{t[0]}_{t[1]}"
        if not f.exists():
            d = lee(url.format(z=Z, x=t[0], y=t[1]))
            f.write_bytes(gzip.decompress(d) if d[:2] == b"\x1f\x8b" else d)
        return (*t, f.read_bytes())

    ts = [(x, y) for x in range(tx(x0), tx(x1) + 1) for y in range(ty(y1), ty(y0) + 1)]
    with ThreadPoolExecutor(8) as ex:
        return list(ex.map(baja, ts))


def capas(ts) -> tuple[gpd.GeoDataFrame, shapely.Geometry]:
    """Autovías con su nombre y suelo residencial."""
    vias, resid = [], []
    for x, y, d in ts:
        t = mvt.decode(d, default_options={"y_coord_down": True})
        for capa, clase, out in (("transportation_name", "motorway", vias), ("landuse", "residential", resid)):
            s = MUNDO / 2 ** Z / t.get(capa, {}).get("extent", 4096)
            m = [s, 0, 0, -s, x * MUNDO / 2 ** Z - MUNDO / 2, MUNDO / 2 - y * MUNDO / 2 ** Z]
            for f in t.get(capa, {}).get("features", []):
                if f["properties"].get("class") == clase:
                    out.append((f["properties"].get("ref"), affine_transform(shape(f["geometry"]), m)))
    g = lambda v: gpd.GeoDataFrame(v, columns=["ref", "geometry"], crs=3857).to_crs(CRS_M)
    return g(vias).dropna(subset=["ref"]), shapely.union_all(g(resid).buffer(0).to_numpy())


def main(zip_mer: str, carpeta: str | None = None) -> int:
    zonas = gpd.read_file(ROOT / "web" / "data" / "barrios.geojson")
    muni = zonas[zonas["tipo_zona"] == "municipio"].to_crs(CRS_M)
    tmp = Path(carpeta or tempfile.mkdtemp())
    tmp.mkdir(parents=True, exist_ok=True)
    vias, resid = capas(teselas(zonas.total_bounds, tmp))
    vias["ref"] = vias["ref"].str.replace(r" BUS-VAO$", "", regex=True).replace({"N-I": "A-1"})
    vias = vias[~vias["ref"].str.match(SIN_OBLIGACION)]

    vias = vias.explode(index_parts=False)
    vias = vias[vias.geom_type == "LineString"]
    puntos = []
    for ref, linea in vias[["ref", "geometry"]].itertuples(index=False):
        k = max(1, round(linea.length / PASO))
        puntos += [(ref, linea.interpolate((i + 0.5) / k, normalized=True)) for i in range(k)]
    puntos = gpd.GeoDataFrame(puntos, columns=["ref", "geometry"], crs=CRS_M)

    crs = gpd.read_file(zip_mer, rows=1).crs
    iso = gpd.read_file(zip_mer, bbox=tuple(muni.to_crs(crs).total_bounds)).to_crs(CRS_M)
    d = shapely.STRtree(iso.geometry.to_numpy()).query_nearest(
        puntos.geometry.to_numpy(), return_distance=True, all_matches=False)[1]
    faltan = gpd.sjoin(puntos[d > CUBIERTO], muni[["barrio_id", "nombre", "geometry"]], predicate="within")

    filas = []
    for (bid, nombre), q in faltan.groupby(["barrio_id", "nombre"]):
        suelo = shapely.intersection(resid, muni.set_index("barrio_id").geometry[bid])
        if not suelo.area:
            continue
        pct = lambda p: shapely.union_all(p.buffer(CERCA).to_numpy()).intersection(suelo).area / suelo.area * 100
        total = pct(q)
        if total >= MINIMO:
            por_via = {r: pct(p) for r, p in q.groupby("ref")}
            refs = sorted((r for r, v in por_via.items() if v >= 0.1), key=lambda r: -por_via[r])
            filas.append((bid, nombre, ", ".join(refs), round(total, 1)))
    out = pd.DataFrame(filas, columns=["barrio_id", "nombre", "vias", "pct_residencial_cerca"])
    out.sort_values("barrio_id").to_csv(OUT, index=False)
    print(out.sort_values("pct_residencial_cerca", ascending=False).to_string(index=False))
    print(f"✓ {len(out)} municipios → {OUT.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    sys.exit(main(*sys.argv[1:3]))
