"""Une todas las fuentes por barrio y genera los datos de la web.

Uso:
    python pipeline/build.py

Lee data/raw/ (lo que hayan descargado download.py y osm.py) y escribe:
  - data/processed/indicadores_barrios.csv   tabla completa para el notebook
  - web/data/barrios.geojson                 geometrías simplificadas + indicadores
  - web/data/meta.json                       fuentes, fechas y medias de la ciudad
"""

from __future__ import annotations

import json
import sys
from datetime import date
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import yaml

sys.path.insert(0, str(Path(__file__).parent))
import indicators as ind  # noqa: E402
from clusters import tipos_y_parecidos  # noqa: E402
from normalize import CRITERIOS, normalize  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
RAW = ROOT / "data" / "raw"
PROCESSED = ROOT / "data" / "processed"
WEB = ROOT / "web" / "data"
DENSIDAD_MINIMA = 500  # hab/km²; por debajo, el barrio no entra en el top 5


def load_barrios() -> gpd.GeoDataFrame:
    shp = next((RAW / "barrios").rglob("*.shp"), None)
    if shp is None:
        sys.exit("Faltan los barrios: ejecuta antes pipeline/download.py barrios")
    gdf = gpd.read_file(shp)
    code = ind._find_col(gdf, "cod_barrio", "codbarrio", "cod_bar", "codbar", "geocodigo")
    name = ind._find_col(gdf, "nombre", "nombar", "barrio")
    dist = ind._find_col(gdf, "nomdis", "distrito")
    if not code or not name:
        sys.exit(f"No reconozco las columnas de barrios: {list(gdf.columns)}")
    out = gpd.GeoDataFrame({
        "barrio_id": gdf[code].astype(str).str.strip(),
        "nombre": gdf[name].astype(str).str.strip().str.title(),
        "distrito": gdf[dist].astype(str).str.strip().str.title() if dist else "",
    }, geometry=gdf.geometry, crs=gdf.crs or ind.CRS_M).to_crs(ind.CRS_M)
    print(f"Barrios: {len(out)}")
    return out


def _code_key(s: pd.Series) -> pd.Series:
    """'011', '11', '11.0' → '11': compara códigos de barrio sin ceros ni decimales."""
    num = pd.to_numeric(s.astype(str).str.strip().str.replace(",", "."), errors="coerce")
    return num.map(lambda v: "" if pd.isna(v) else str(int(v)))


def _name_key(s: pd.Series) -> pd.Series:
    return (s.astype(str).str.normalize("NFKD").str.encode("ascii", "ignore").str.decode("ascii")
            .str.lower().str.replace(r"[^a-z]", "", regex=True))


def load_poblacion(barrios: gpd.GeoDataFrame) -> pd.Series:
    """Población total por barrio del Panel de indicadores (último año disponible).

    Busca, por orden, 'Número habitantes' y, si no hay filas por barrio, la
    densidad (hab./ha.) multiplicada por la superficie del barrio.
    """
    empty = pd.Series(np.nan, index=barrios["barrio_id"])
    csv = next((RAW / "poblacion").glob("*.csv"), None)
    if csv is None:
        print("  ! Población: falta el Panel de indicadores")
        return empty
    df = ind.read_csv_any(csv, sep=None, engine="python")
    ind_col = ind._find_col(df, "indicador_completo")
    val_col = ind._find_col(df, "valor_indicador")
    bar_col = ind._find_col(df, "cod_barrio")
    fecha_col = ind._find_col(df, "fecha_indicador", "año")
    if not all([ind_col, val_col, bar_col]):
        print(f"  ! Población: no reconozco las columnas {list(df.columns)[:12]}…")
        return empty
    df = df[_code_key(df[bar_col]) != ""]
    label = df[ind_col].astype(str).str.strip().str.lower()
    area_ha = pd.Series((barrios.area / 1e4).to_numpy(), index=_code_key(barrios["barrio_id"]).to_numpy())
    bkeys = _code_key(barrios["barrio_id"])

    for name, factor in (("número habitantes", None), ("población densidad (hab./ha.)", area_ha)):
        rows = df[label == name]
        print(f"  · Panel: {len(rows)} filas por barrio de «{name}»")
        if rows.empty:
            continue
        if fecha_col:
            fechas = pd.to_datetime(rows[fecha_col], dayfirst=True, errors="coerce")
            rows = rows[fechas == fechas.max()]
        v = rows[val_col]
        vals = v if pd.api.types.is_numeric_dtype(v) else pd.to_numeric(
            v.astype(str).str.replace(".", "", regex=False).str.replace(",", ".", regex=False), errors="coerce")
        pop = pd.Series(vals.to_numpy(), index=_code_key(rows[bar_col]).to_numpy())
        pop = pop[~pop.index.duplicated()]
        found = pd.Series(pop.reindex(bkeys).to_numpy(), index=barrios["barrio_id"].to_numpy())
        if found.notna().sum() < len(barrios) / 2 and "barrio" in rows.columns:
            by_name = pd.Series(vals.to_numpy(), index=_name_key(rows["barrio"]).to_numpy())
            by_name = by_name[~by_name.index.duplicated()]
            found = pd.Series(by_name.reindex(_name_key(barrios["nombre"])).to_numpy(),
                              index=barrios["barrio_id"].to_numpy())
        if factor is not None:
            found = found * factor.reindex(bkeys).to_numpy()
        print(f"  · Población encontrada para {found.notna().sum()} de {len(barrios)} barrios "
              f"(muestra códigos Panel {pop.index[:5].tolist()} · barrios {bkeys[:5].tolist()})")
        if found.notna().sum() >= len(barrios) / 2:
            return found.round(0)
    return empty


def main() -> int:
    barrios = load_barrios()
    barrios["poblacion"] = load_poblacion(barrios).to_numpy()
    if barrios["poblacion"].isna().all():
        print("  ! Sin población: verde y servicios se calculan por km² en vez de por habitante")
        barrios["poblacion"] = barrios.area / 1e6
    else:
        # Un barrio suelto sin dato toma la densidad mediana × su superficie
        dens = (barrios["poblacion"] / barrios.area).median()
        barrios["poblacion"] = barrios["poblacion"].fillna(barrios.area * dens)

    empty = pd.Series(np.nan, index=barrios["barrio_id"], dtype=float)

    def safe(name, fn, fallback):
        """Un indicador que falla no detiene el resto: queda como 'sin datos'."""
        print(f"→ {name}")
        try:
            return fn(barrios, RAW)
        except Exception as exc:
            print(f"  ✗ {name}: {type(exc).__name__}: {exc}")
            return fallback

    alquiler = safe("Alquiler", ind.alquiler, empty)
    aire, aire_dist = safe("Aire", ind.aire, (empty, empty))
    ruido = safe("Ruido", ind.ruido, empty)
    transporte = safe("Transporte", ind.transporte, empty)
    verde = safe("Verde", ind.verde, empty)
    serv = safe("Servicios", ind.servicios_por_categoria, pd.DataFrame(index=barrios["barrio_id"]))

    df = barrios.drop(columns="geometry").set_index("barrio_id")
    df["area_km2"] = (barrios.set_index("barrio_id").area / 1e6).round(3)
    # Barrios casi sin viviendas (monte, parques, aeropuerto): siguen en el mapa,
    # pero la web no los recomienda en el top 5
    df["densidad_hab_km2"] = (df["poblacion"] / df["area_km2"]).round(0)
    df["baja_densidad"] = df["densidad_hab_km2"] < DENSIDAD_MINIMA
    print(f"Barrios de baja densidad (< {DENSIDAD_MINIMA} hab/km²): {', '.join(df.loc[df['baja_densidad'], 'nombre'])}")
    raw_cols = {"alquiler": alquiler, "aire": aire, "ruido": ruido,
                "transporte": transporte, "verde": verde}
    for k, s in raw_cols.items():
        df[f"{k}_valor"] = s.reindex(df.index).round(2)
    df["aire_dist_estacion_m"] = aire_dist.reindex(df.index).round(0)
    for c in serv.columns:
        df[f"serv_{c}"] = serv[c].reindex(df.index)
    # Servicios: cada categoría se normaliza por separado y se promedia
    df["servicios_valor"] = (pd.concat([normalize(serv[c], True) for c in serv.columns], axis=1)
                             .mean(axis=1).reindex(df.index).round(1) if len(serv.columns) else np.nan)

    for crit, higher in CRITERIOS.items():
        df[f"{crit}_norm"] = normalize(df[f"{crit}_valor"], higher).round(1)

    # Tipos de barrio (k-means) y los 3 barrios más parecidos a cada uno
    tipo, parecidos, meta_tipos = tipos_y_parecidos(df)
    df["tipo"], df["parecidos"] = tipo, parecidos

    PROCESSED.mkdir(parents=True, exist_ok=True)
    df.to_csv(PROCESSED / "indicadores_barrios.csv")

    # GeoJSON ligero para la web: geometría simplificada (~5 m) y 5 decimales
    web = barrios[["barrio_id", "geometry"]].merge(df.reset_index(), on="barrio_id")
    web["geometry"] = web.simplify(5, preserve_topology=True)
    # Punto interior para colocar etiquetas y marcadores (el centroide puede caer fuera)
    pts = web.representative_point().to_crs("EPSG:4326")
    web["label_lon"], web["label_lat"] = pts.x.round(5), pts.y.round(5)
    web = web.to_crs("EPSG:4326")
    WEB.mkdir(parents=True, exist_ok=True)
    web.to_file(WEB / "barrios.geojson", driver="GeoJSON", COORDINATE_PRECISION=5)
    if "distrito" in web.columns:
        distritos(web).to_file(WEB / "distritos.geojson", driver="GeoJSON", COORDINATE_PRECISION=5)

    manifest = json.loads((RAW / "manifest.json").read_text()) if (RAW / "manifest.json").exists() else {}
    cfg = yaml.safe_load((Path(__file__).parent / "sources.yaml").read_text(encoding="utf-8"))
    meta = {
        "generado": date.today().isoformat(),
        "demo": False,
        "medias": {c: round(float(df[f"{c}_valor"].mean()), 2) if df[f"{c}_valor"].notna().any() else None
                   for c in CRITERIOS},
        "fuentes": [{"id": s["id"], "titulo": s["titulo"], "licencia": s.get("licencia"),
                     "ficha": s.get("ficha"),
                     "descargado": manifest.get("ejecutado") if manifest.get("fuentes", {}).get(s["id"], {}).get("estado") == "ok" else None}
                    for s in cfg["madrid"]] + [{"id": "osm", "titulo": "OpenStreetMap (zonas verdes y servicios)",
                                                "licencia": cfg["osm"]["licencia"], "ficha": "https://www.openstreetmap.org/copyright"}],
        "tipos": meta_tipos,
    }
    (WEB / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2))

    print("\nCobertura por criterio (barrios con dato):")
    for c in CRITERIOS:
        print(f"  {c:11} {df[f'{c}_valor'].notna().sum():3d} / {len(df)}")
    return 0


def distritos(barrios: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    """Contornos de distrito para la web (se dibujan encima de los barrios).

    Une los barrios de cada distrito con un pequeño buffer de ida y vuelta para
    cerrar las rendijas que deja la simplificación entre barrios vecinos.
    """
    g = barrios[["distrito", "geometry"]].to_crs("EPSG:25830")
    g["geometry"] = g.buffer(2)
    d = g.dissolve(by="distrito").reset_index()
    d["geometry"] = d.buffer(-2).simplify(15, preserve_topology=True)
    return d.to_crs("EPSG:4326")


if __name__ == "__main__":
    sys.exit(main())
