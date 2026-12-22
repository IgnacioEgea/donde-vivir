"""Lista urbanizaciones, colonias, pedanías y otras zonas con nombre propio, y en qué zona del mapa caen.

Uso:
    python scripts/build_lugares.py     # → web/data/lugares.json

El mapa puntúa barrios y municipios, pero mucha gente dice que vive en su
urbanización («Parquelagos») y no en su municipio («Galapagar»). El buscador usa
esta lista para llevar de una a otro.

Salen de OpenStreetMap: núcleos de población (place=*) y suelo residencial con
nombre (landuse=residential). Va aparte del pipeline principal porque casi nunca
cambian. Necesita osmium-tool, como pipeline/osm.py.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
import tempfile
import unicodedata
from datetime import date
from pathlib import Path

import geopandas as gpd
import pandas as pd
import yaml
from shapely.geometry import shape

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "pipeline"))
from download import download  # noqa: E402

ZONAS = ROOT / "web" / "data" / "barrios.geojson"
OUT = ROOT / "web" / "data" / "lugares.json"
# De más a menos fiable: si un nombre se repite en una zona, se queda el primero
PLACES = ["town", "village", "suburb", "quarter", "neighbourhood", "hamlet"]
GENERICO = re.compile(r"^(urbanizacion|urb|colonia|conjunto residencial|residencial|barrio)\b\.?\s*(de\s+)?")


# Suelo residencial con un nombre que nadie usaría para decir dónde vive
NO_ES_LUGAR = re.compile(r"^(parcela|edificios?|residencia|bloques?|viviendas|manzana)\b", re.I)


def clave(nombre: str) -> str:
    """'Urbanización Parque Lagos' y 'Parquelagos' → la misma clave."""
    s = unicodedata.normalize("NFD", str(nombre).lower().strip())
    s = "".join(c for c in s if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]", "", GENERICO.sub("", s) or s)


def nombre_valido(nombre: str) -> bool:
    """Descarta códigos, parcelas y edificios sueltos ('R-3', '12', 'Parcela 6')."""
    return not NO_ES_LUGAR.match(nombre) and len(re.findall(r"[^\W\d_]", nombre)) >= 3 and len(nombre) <= 60


def lugares_osm() -> pd.DataFrame:
    """nombre, orden (fiabilidad), lon, lat."""
    url = yaml.safe_load((ROOT / "pipeline" / "sources.yaml").read_text(encoding="utf-8"))["osm"]["extracto"]
    with tempfile.TemporaryDirectory() as tmp:
        pbf, sub = download(url, Path(tmp)), Path(tmp) / "sub.osm.pbf"
        subprocess.run(["osmium", "tags-filter", str(pbf), f"nwr/place={','.join(PLACES)}",
                        "wr/landuse=residential", "-o", str(sub)], check=True)
        texto = subprocess.run(["osmium", "export", str(sub), "-f", "geojsonseq",
                                "--geometry-types=point,polygon", "-o", "-"],
                               check=True, capture_output=True, text=True).stdout
    filas = []
    for linea in texto.splitlines():
        linea = linea.strip().lstrip("\x1e")
        if not linea:
            continue
        f = json.loads(linea)
        pr = f.get("properties") or {}
        nombre = re.sub(r"\s+", " ", pr.get("name") or "").strip()
        if pr.get("place") in PLACES:
            orden = PLACES.index(pr["place"])
        elif pr.get("landuse") == "residential":
            orden = len(PLACES)
        else:
            continue
        if nombre_valido(nombre):
            p = shape(f["geometry"]).representative_point()
            filas.append((nombre, orden, p.x, p.y))
    df = pd.DataFrame(filas, columns=["nombre", "orden", "lon", "lat"])
    print(f"  ✓ OpenStreetMap: {len(df)} lugares con nombre")
    return df


def asigna(lugares: pd.DataFrame, zonas: gpd.GeoDataFrame) -> list[list]:
    """[nombre, zona, lon, lat] sin repetidos ni lugares que se llamen como su propia zona.

    Tampoco entran los distritos de la capital: su punto cae en un solo barrio y engañaría
    (el buscador ya los resuelve con todos sus barrios).
    """
    distritos = {clave(d) for d in zonas["distrito"].dropna() if d}
    puntos = gpd.GeoDataFrame(lugares, geometry=gpd.points_from_xy(lugares["lon"], lugares["lat"]), crs=4326)
    df = gpd.sjoin(puntos, zonas[["barrio_id", "nombre", "tipo_zona", "geometry"]].rename(columns={"nombre": "zona"}),
                   predicate="within")
    df["clave"] = df["nombre"].map(clave)
    df = df[df["clave"] != df["zona"].map(clave)]
    df = df[(df["tipo_zona"] != "barrio") | ~df["clave"].isin(distritos)]
    df = df.sort_values(["orden", "nombre"], kind="stable").drop_duplicates(["barrio_id", "clave"])
    df = df.sort_values(["nombre", "barrio_id"])
    return [[r.nombre, r.barrio_id, round(r.lon, 4), round(r.lat, 4)] for r in df.itertuples()]


def main() -> int:
    zonas = gpd.read_file(ZONAS)
    out = asigna(lugares_osm(), zonas)
    print(f"{len(out)} lugares en {len({z for _, z, *_ in out})} de {len(zonas)} zonas")
    if len(out) < 500:
        print("  ✗ faltan demasiados: no se guarda")
        return 1
    OUT.write_text(json.dumps({"generado": date.today().isoformat(), "lugares": out},
                              ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
    print(f"  ✓ {OUT.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
