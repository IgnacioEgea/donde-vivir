"""Extrae de OpenStreetMap las zonas verdes, los servicios y el suelo residencial
de la Comunidad de Madrid.

Uso:
    python pipeline/osm.py

Descarga el extracto de la Comunidad de Madrid de Geofabrik (un .osm.pbf de
~80 MB, actualizado a diario) y lo filtra con osmium-tool (apt install
osmium-tool). Antes se usaba Overpass, pero las consultas de toda la región
fallaban a menudo en el servidor público.

Guarda un GeoJSON por categoría en data/raw/osm/:
  - verde.geojson: polígonos (parques, jardines públicos, áreas recreativas)
  - residencial.geojson: polígonos (landuse=residential)
  - <servicio>.geojson: puntos (punto interior de cada elemento)

Una categoría extraída hace menos de OSM_MAX_AGE_DAYS días (7 por defecto) no
se vuelve a calcular. Con OSM_MAX_AGE_DAYS=0 se descarga todo de nuevo.

Datos © colaboradores de OpenStreetMap, licencia ODbL.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import requests
import yaml
from shapely.geometry import mapping, shape

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "data" / "raw" / "osm"
CONFIG = yaml.safe_load((Path(__file__).parent / "sources.yaml").read_text(encoding="utf-8"))["osm"]
HEADERS = {"User-Agent": "donde-vivir-pipeline/0.1"}
MAX_AGE_DAYS = float(os.environ.get("OSM_MAX_AGE_DAYS", "7"))
POLIGONOS = ("verde", "naturaleza", "residencial")
FILTRO = re.compile(r'^(nwr|nw|nr|wr|n|w|r)((?:\["[^"]+"(?:!=|=)"[^"]*"\])+)$')
CONDICION = re.compile(r'\["([^"]+)"(!=|=)"([^"]*)"\]')


def parse_filter(f: str) -> tuple[str, list[tuple[str, str, str]]]:
    """'nwr["leisure"="garden"]["access"!="private"]' → ('nwr/leisure=garden', condiciones)."""
    m = FILTRO.match(f.strip())
    if not m:
        raise ValueError(f"Filtro OSM no soportado: {f}")
    conds = CONDICION.findall(m.group(2))
    k, op, v = conds[0]
    if op != "=":
        raise ValueError(f"La primera condición debe ser una igualdad: {f}")
    return f"{m.group(1)}/{k}={v}", conds


def matches(props: dict, conds: list[tuple[str, str, str]]) -> bool:
    return all((props.get(k) == v) if op == "=" else (props.get(k) != v) for k, op, v in conds)


def pbf_path() -> Path:
    """Extracto de Geofabrik, reutilizado si tiene menos de MAX_AGE_DAYS días."""
    path = OUT / CONFIG["extracto"].rsplit("/", 1)[-1]
    if path.exists() and (time.time() - path.stat().st_mtime) / 86400 < MAX_AGE_DAYS:
        print(f"→ Extracto OSM: se reutiliza {path.name}", flush=True)
        return path
    print(f"→ Extracto OSM: {CONFIG['extracto']}", flush=True)
    tmp = path.with_suffix(".part")
    with requests.get(CONFIG["extracto"], headers=HEADERS, timeout=300, stream=True) as r:
        r.raise_for_status()
        with open(tmp, "wb") as f:
            for chunk in r.iter_content(chunk_size=1 << 20):
                f.write(chunk)
    tmp.replace(path)
    print(f"  ✓ {path.stat().st_size / 1e6:.0f} MB", flush=True)
    return path


def extract(pbf: Path, filters: list[str], polygons: bool) -> list[dict]:
    parsed = [parse_filter(f) for f in filters]
    with tempfile.TemporaryDirectory() as tmp:
        sub = Path(tmp) / "sub.osm.pbf"
        subprocess.run(["osmium", "tags-filter", str(pbf), *sorted({e for e, _ in parsed}),
                        "-o", str(sub), "--overwrite"], check=True)
        out = subprocess.run(["osmium", "export", str(sub), "-f", "geojsonseq", "--add-unique-id=type_id",
                              "--geometry-types=" + ("polygon" if polygons else "point,polygon"), "-o", "-"],
                             check=True, capture_output=True, text=True).stdout
    feats = []
    for line in out.splitlines():
        line = line.strip().lstrip("\x1e")
        if not line:
            continue
        f = json.loads(line)
        tags = f.get("properties") or {}
        if not any(matches(tags, conds) for _, conds in parsed):
            continue
        props = {"osm_id": f.get("id"), "name": tags.get("name"),
                 **{k: tags[k] for k in ("leisure", "landuse", "natural", "amenity", "shop", "tourism", "healthcare") if k in tags}}
        geom = shape(f["geometry"])
        if geom.is_empty:
            continue
        if not polygons and geom.geom_type != "Point":
            geom = geom.representative_point()
        feats.append({"type": "Feature", "properties": props, "geometry": mapping(geom)})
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
    pendientes = {}
    for cat, filters in CONFIG["categorias"].items():
        age = fetched_age_days(OUT / f"{cat}.geojson")
        if age is not None and age < MAX_AGE_DAYS:
            print(f"→ OSM {cat}: se reutiliza la extracción de hace {age:.1f} días", flush=True)
        else:
            pendientes[cat] = filters
    if not pendientes:
        return 0
    try:
        pbf = pbf_path()
    except Exception as exc:
        print(f"  ✗ No se pudo descargar el extracto: {exc}")
        return 1
    errors = 0
    for cat, filters in pendientes.items():
        print(f"→ OSM {cat}", flush=True)
        try:
            feats = extract(pbf, filters, cat in POLIGONOS)
            (OUT / f"{cat}.geojson").write_text(json.dumps(
                {"type": "FeatureCollection", "descargado": time.time(), "features": feats}, ensure_ascii=False))
            print(f"  ✓ {len(feats)} elementos")
        except Exception as exc:
            errors += 1
            print(f"  ✗ {exc}")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
