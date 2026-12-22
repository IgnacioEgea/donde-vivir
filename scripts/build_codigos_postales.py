"""Relaciona cada código postal de la Comunidad de Madrid con sus zonas del mapa.

Uso:
    python scripts/build_codigos_postales.py     # → web/data/codigos-postales.json

Los códigos postales no siguen los límites de los barrios: uno puede repartirse
entre varios. Se cuentan las direcciones de cada código que caen dentro de cada
zona y se ordenan de más a menos.

- Capital: direcciones vigentes del callejero oficial del Ayuntamiento (cada
  portal, con su código postal y sus coordenadas).
- Resto de municipios: lista código postal → municipio de GeoNames, contrastada
  con las direcciones de OpenStreetMap que llevan código postal.

Va aparte del pipeline principal porque los códigos postales casi nunca cambian.
Necesita osmium-tool, como pipeline/osm.py.
"""

from __future__ import annotations

import io
import json
import re
import subprocess
import sys
import tempfile
import unicodedata
import zipfile
from datetime import date
from pathlib import Path

import geopandas as gpd
import pandas as pd
import yaml
from shapely.geometry import shape

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "pipeline"))
from download import download, resolve_ckan  # noqa: E402

ZONAS = ROOT / "web" / "data" / "barrios.geojson"
OUT = ROOT / "web" / "data" / "codigos-postales.json"
# El fichero cambia de nombre en cada actualización: se pide la URL vigente a la API del portal
CALLEJERO = {"ckan": {"api": "https://datos.madrid.es/api/3/action/package_show",
                      "paquete": "213605-0-callejero-oficial-madrid",
                      "recurso": "213605-4-callejero-oficial-madrid-csv"}}
GEONAMES = "https://download.geonames.org/export/zip/ES.zip"
CP_MADRID = re.compile(r"^28\d{3}$")
MIN_PARTE = 0.03   # una zona con menos del 3 % de las direcciones del código no se lista
MIN_DIRECCIONES = 3
# Un código de OSM que GeoNames no da para ese municipio solo vale si se repite mucho
OSM_MIN_DIRECCIONES = 20
OSM_MIN_PARTE = 0.10
OSM_MAYORIA = 0.50  # en un pueblo con pocas direcciones basta con que sea el de la mayoría

FUENTES = [
    {"titulo": "Callejero oficial. Relación de direcciones vigentes (códigos postales de la capital)",
     "licencia": "CC BY 4.0 · Ayuntamiento de Madrid",
     "ficha": "https://datos.gob.es/catalogo/l01280796-callejero-oficial-del-ayuntamiento-de-madrid1"},
    {"titulo": "GeoNames. Códigos postales de España (resto de municipios)",
     "licencia": "CC BY 4.0 · GeoNames", "ficha": "https://download.geonames.org/export/zip/"},
]


def get(url: str) -> bytes:
    with tempfile.TemporaryDirectory() as tmp:
        return download(url, Path(tmp)).read_bytes()


def normaliza_cp(s: pd.Series) -> pd.Series:
    """'28013.0', ' 28013' → '28013'; lo que no sea un código de Madrid → NaN."""
    s = s.astype("string").str.strip().str.replace(r"\.0$", "", regex=True)
    return s.where(s.str.match(CP_MADRID))


def direcciones_capital() -> pd.DataFrame:
    """Portales de la capital: cp, lon, lat."""
    urls = resolve_ckan(CALLEJERO)
    if not urls:
        raise RuntimeError("el portal del Ayuntamiento no da la URL del callejero")
    print(f"  · {urls[0]}")
    raw = get(urls[0])
    try:
        texto = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        texto = raw.decode("latin-1")
    df = pd.read_csv(io.StringIO(texto), sep=";", dtype="string")
    df.columns = [c.strip().upper() for c in df.columns]
    # Las coordenadas UTM (ETRS89, huso 30) son números limpios; LATITUD/LONGITUD van en grados y minutos
    num = lambda c: pd.to_numeric(df[c].str.replace(",", "."), errors="coerce")
    pts = gpd.GeoSeries(gpd.points_from_xy(num("UTMX_ETRS"), num("UTMY_ETRS")), crs=25830)
    ok = num("UTMX_ETRS").between(400_000, 500_000) & num("UTMY_ETRS").between(4_400_000, 4_600_000)
    pts = pts.where(ok).to_crs(4326)
    out = pd.DataFrame({"cp": normaliza_cp(df["COD_POSTAL"]), "lon": pts.x, "lat": pts.y}).dropna()
    print(f"  ✓ callejero de la capital: {len(out)} de {len(df)} direcciones con código postal")
    return out


def direcciones_osm() -> pd.DataFrame:
    """Direcciones de OpenStreetMap con addr:postcode: cp, lon, lat."""
    url = yaml.safe_load((ROOT / "pipeline" / "sources.yaml").read_text(encoding="utf-8"))["osm"]["extracto"]
    with tempfile.TemporaryDirectory() as tmp:
        pbf, sub = Path(tmp) / "madrid.osm.pbf", Path(tmp) / "sub.osm.pbf"
        pbf.write_bytes(get(url))
        subprocess.run(["osmium", "tags-filter", str(pbf), "nwr/addr:postcode", "-o", str(sub)], check=True)
        texto = subprocess.run(["osmium", "export", str(sub), "-f", "geojsonseq", "-o", "-"],
                               check=True, capture_output=True, text=True).stdout
    filas = []
    for linea in texto.splitlines():
        linea = linea.strip().lstrip("\x1e")
        if not linea:
            continue
        f = json.loads(linea)
        cp = (f.get("properties") or {}).get("addr:postcode")
        if cp:
            p = shape(f["geometry"]).representative_point()
            filas.append((cp, p.x, p.y))
    df = pd.DataFrame(filas, columns=["cp", "lon", "lat"])
    df["cp"] = normaliza_cp(df["cp"])
    df = df.dropna()
    print(f"  ✓ OpenStreetMap: {len(df)} direcciones con código postal")
    return df


def clave(nombre: str) -> str:
    """'La Hiruela' e 'Hiruela, La' → la misma clave, sin tildes ni signos."""
    s = unicodedata.normalize("NFD", str(nombre).lower())
    palabras = re.findall(r"[a-zñ]+", "".join(c for c in s if not unicodedata.combining(c)))
    return " ".join(sorted(w for w in palabras if w not in {"el", "la", "los", "las", "de", "del", "y"}))


def codigos_geonames(municipios: dict[str, str]) -> set[tuple[str, str]]:
    """Pares (código postal, código INE del municipio). `municipios`: nombre → código INE.

    Algunas localidades de GeoNames no traen el código INE: se buscan por nombre.
    """
    with zipfile.ZipFile(io.BytesIO(get(GEONAMES))) as z:
        df = pd.read_csv(z.open("ES.txt"), sep="\t", header=None, dtype="string", usecols=[1, 2, 7, 8],
                         names=range(12))
    df = df[df[1].str.match(CP_MADRID, na=False)]
    # «Horcajo de la Sierra-Aoslos» también se busca por cada uno de sus pueblos
    por_nombre = {clave(parte): ine for n, ine in municipios.items() for parte in [n, *re.split(r"-| y ", n)]}
    con_ine = df[df[8].notna()]
    pares = set(zip(con_ine[1], con_ine[8].str.zfill(5)))
    for col in (2, 7):  # localidad y municipio
        nombres = df[df[col].notna()]
        pares |= {(cp, por_nombre[clave(n)]) for cp, n in zip(nombres[1], nombres[col]) if clave(n) in por_nombre}
    print(f"  ✓ GeoNames: {len(pares)} pares código postal-municipio")
    return pares


def cuenta(direcciones: pd.DataFrame, zonas: gpd.GeoDataFrame) -> pd.DataFrame:
    """Número de direcciones de cada código postal dentro de cada zona: cp, barrio_id, n."""
    pts = gpd.GeoDataFrame(direcciones[["cp"]], crs=4326,
                           geometry=gpd.points_from_xy(direcciones["lon"], direcciones["lat"]))
    j = gpd.sjoin(pts, zonas[["barrio_id", "geometry"]], predicate="within")
    return j.groupby(["cp", "barrio_id"]).size().rename("n").reset_index()


def filtra_osm(n: pd.DataFrame, geonames: set[tuple[str, str]]) -> pd.DataFrame:
    """Descarta códigos mal escritos en OSM: o los confirma GeoNames o se repiten mucho."""
    en_geonames = [(cp, z.removeprefix("m")) in geonames for cp, z in zip(n["cp"], n["barrio_id"])]
    parte = n["n"] / n.groupby("barrio_id")["n"].transform("sum")
    return n[pd.Series(en_geonames, index=n.index, dtype=bool)
             | ((n["n"] >= OSM_MIN_DIRECCIONES) & (parte >= OSM_MIN_PARTE))
             | ((n["n"] >= MIN_DIRECCIONES) & (parte >= OSM_MAYORIA))]


def relaciona(capital: pd.DataFrame, municipios: pd.DataFrame, geonames: set[tuple[str, str]],
              ids: set[str]) -> dict[str, list[str]]:
    """{código postal: [zonas, de más a menos direcciones]}."""
    n = pd.concat([capital, filtra_osm(municipios, geonames)], ignore_index=True)
    parte = n["n"] / n.groupby("cp")["n"].transform("sum")
    mayor = n["n"] == n.groupby("cp")["n"].transform("max")
    n = n[mayor | ((n["n"] >= MIN_DIRECCIONES) & (parte >= MIN_PARTE))]
    out: dict[str, list[str]] = {}
    for r in n.sort_values(["cp", "n", "barrio_id"], ascending=[True, False, True]).itertuples():
        out.setdefault(r.cp, []).append(r.barrio_id)
    # Municipios que GeoNames asigna al código y en OSM no tienen direcciones
    for cp, ine in sorted(geonames):
        z = f"m{ine}"
        if z in ids and z not in out.setdefault(cp, []):
            out[cp].append(z)
    return {cp: z for cp, z in sorted(out.items()) if z}


def main() -> int:
    zonas = gpd.read_file(ZONAS)
    es_barrio = zonas["tipo_zona"] == "barrio"
    ids = set(zonas["barrio_id"])
    capital = cuenta(direcciones_capital(), zonas[es_barrio])
    municipios = cuenta(direcciones_osm(), zonas[~es_barrio])
    muni = zonas[~es_barrio]
    geonames = codigos_geonames(dict(zip(muni["nombre"], muni["barrio_id"].str.removeprefix("m"))))
    cps = relaciona(capital, municipios, geonames, ids)

    sin_cp = ids - {z for zs in cps.values() for z in zs}
    print(f"\n{len(cps)} códigos postales; {len(ids) - len(sin_cp)} de {len(ids)} zonas con código")
    if sin_cp:
        for z in zonas[zonas["barrio_id"].isin(sin_cp)].itertuples():
            osm = municipios[municipios["barrio_id"] == z.barrio_id]
            print(f"  sin código: {z.nombre} ({z.barrio_id}); en OSM: {dict(zip(osm['cp'], osm['n']))}")
    if len(cps) < 200 or len(sin_cp) > 0.05 * len(ids):
        print("  ✗ faltan demasiados: no se guarda")
        return 1
    OUT.write_text(json.dumps({"generado": date.today().isoformat(), "fuentes": FUENTES, "cp": cps},
                              ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
    print(f"  ✓ {OUT.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
