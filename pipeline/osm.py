"""Descarga de OpenStreetMap (Overpass) las zonas verdes, los servicios y el suelo
residencial de la Comunidad de Madrid.

Uso:
    python pipeline/osm.py

Guarda un GeoJSON por categoría en data/raw/osm/:
  - verde.geojson: polígonos (parques, jardines públicos, áreas recreativas)
  - residencial.geojson: polígonos (landuse=residential)
  - <servicio>.geojson: puntos (centroide de cada elemento)

Una categoría descargada hace menos de OSM_MAX_AGE_DAYS días (7 por defecto) no
se vuelve a pedir: OpenStreetMap cambia poco y Overpass es lento. Con
OSM_MAX_AGE_DAYS=0 se descarga todo de nuevo.

Datos © colaboradores de OpenStreetMap, licencia ODbL.
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

import requests
import yaml
from shapely.geometry import LineString, Point, mapping
from shapely.ops import polygonize, unary_union

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "data" / "raw" / "osm"
CONFIG = yaml.safe_load((Path(__file__).parent / "sources.yaml").read_text(encoding="utf-8"))["osm"]
HEADERS = {"User-Agent": "donde-vivir-pipeline/0.1"}
MAX_AGE_DAYS = float(os.environ.get("OSM_MAX_AGE_DAYS", "7"))


def build_query(filters: list[str], polygons: bool) -> str:
    body = "\n".join(f"  {f}(area.madrid);" for f in filters)
    out = "out geom;" if polygons else "out center;"
    return f"""[out:json][timeout:600][maxsize:1073741824];
{CONFIG['area']}->.madrid;
(
{body}
);
{out}"""


MIRRORS = [CONFIG["overpass"], "https://overpass.kumi.systems/api/interpreter",
           "https://overpass.private.coffee/api/interpreter"]


def overpass(query: str, retries: int = 3) -> dict:
    """Consulta Overpass reintentando y probando servidores alternativos si el principal falla."""
    last = None
    for attempt in range(1, retries + 1):
        for url in MIRRORS:
            try:
                r = requests.post(url, data={"data": query}, headers=HEADERS, timeout=660)
                if r.status_code in (429, 502, 503, 504):
                    last = f"{r.status_code} en {url}"
                    continue
                r.raise_for_status()
                data = r.json()
                # Algún servidor alternativo responde vacío si no tiene el área
                # indexada: se trata como fallo y se prueba el siguiente
                if not data.get("elements"):
                    last = f"respuesta vacía en {url}"
                    continue
                return data
            except requests.RequestException as exc:
                last = str(exc)
        time.sleep(20 * attempt)
    raise RuntimeError(f"Overpass no respondió ({last})")


def element_polygons(el: dict):
    """Convierte una vía cerrada o una relación multipolígono en polígonos."""
    if el["type"] == "way" and "geometry" in el:
        coords = [(p["lon"], p["lat"]) for p in el["geometry"]]
        if len(coords) >= 4 and coords[0] == coords[-1]:
            return list(polygonize([LineString(coords)]))
        return []
    if el["type"] == "relation":
        outers = [LineString([(p["lon"], p["lat"]) for p in m["geometry"]])
                  for m in el.get("members", [])
                  if m.get("role") in ("outer", "") and m.get("geometry")]
        inners = [LineString([(p["lon"], p["lat"]) for p in m["geometry"]])
                  for m in el.get("members", []) if m.get("role") == "inner" and m.get("geometry")]
        polys = list(polygonize(unary_union(outers))) if outers else []
        if inners and polys:
            holes = unary_union(list(polygonize(unary_union(inners))))
            polys = [p.difference(holes) for p in polys]
        return polys
    return []


def to_features(data: dict, polygons: bool) -> list[dict]:
    feats = []
    for el in data.get("elements", []):
        tags = el.get("tags", {})
        props = {"osm_id": f"{el['type']}/{el['id']}", "name": tags.get("name"),
                 **{k: tags[k] for k in ("leisure", "landuse", "amenity", "shop", "healthcare")
                    if k in tags}}
        if polygons:
            for geom in element_polygons(el):
                if not geom.is_empty:
                    feats.append({"type": "Feature", "properties": props, "geometry": mapping(geom)})
        else:
            if "lat" in el:
                pt = Point(el["lon"], el["lat"])
            elif "center" in el:
                pt = Point(el["center"]["lon"], el["center"]["lat"])
            else:
                continue
            feats.append({"type": "Feature", "properties": props, "geometry": mapping(pt)})
    return feats


def fetched_age_days(path: Path) -> float | None:
    """Días desde que se descargó una categoría (None si no hay descarga válida)."""
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text())
    except ValueError:
        return None
    if not data.get("features"):
        return None
    stamp = data.get("descargado", path.stat().st_mtime)
    return (time.time() - stamp) / 86400


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    errors = 0
    for cat, filters in CONFIG["categorias"].items():
        polygons = cat in ("verde", "residencial")
        path = OUT / f"{cat}.geojson"
        age = fetched_age_days(path)
        if age is not None and age < MAX_AGE_DAYS:
            print(f"→ OSM {cat}: se reutiliza la descarga de hace {age:.1f} días", flush=True)
            continue
        print(f"→ OSM {cat}", flush=True)
        try:
            data = overpass(build_query(filters, polygons))
            feats = to_features(data, polygons)
            path.write_text(json.dumps({"type": "FeatureCollection", "descargado": time.time(),
                                        "features": feats}, ensure_ascii=False))
            print(f"  ✓ {len(feats)} elementos")
        except Exception as exc:
            errors += 1
            print(f"  ✗ {exc}")
        time.sleep(5)  # cortesía con el servidor público de Overpass
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
