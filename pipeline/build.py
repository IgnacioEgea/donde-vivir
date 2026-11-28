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
from normalize import CRITERIOS, normalize  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
RAW = ROOT / "data" / "raw"
PROCESSED = ROOT / "data" / "processed"
WEB = ROOT / "web" / "data"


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


def load_poblacion(barrios: gpd.GeoDataFrame) -> pd.Series:
    """Población total por barrio del Panel de indicadores (último año disponible)."""
    csv = next((RAW / "poblacion").glob("*.csv"), None)
    if csv is None:
        print("  ! Población: falta el Panel de indicadores; verde y servicios se calcularán por km²")
        return pd.Series(np.nan, index=barrios["barrio_id"])
    df = ind.read_csv_any(csv, sep=None, engine="python")
    ind_col = ind._find_col(df, "indicador_completo", "indicador")
    val_col = ind._find_col(df, "valor_indicador", "valor")
    bar_col = ind._find_col(df, "cod_barrio", "codigo_barrio")
    fecha_col = ind._find_col(df, "fecha", "año", "ano")
    if not all([ind_col, val_col, bar_col]):
        print(f"  ! Población: no reconozco las columnas {list(df.columns)[:12]}…")
        return pd.Series(np.nan, index=barrios["barrio_id"])
    rows = df[df[ind_col].astype(str).str.strip().str.lower().isin(["número habitantes", "numero habitantes"])]
    rows = rows[rows[bar_col].notna() & (rows[bar_col].astype(str).str.strip() != "")]
    if fecha_col and len(rows):
        rows = rows[rows[fecha_col] == rows[fecha_col].max()]
    vals = pd.to_numeric(rows[val_col].astype(str).str.replace(".", "", regex=False)
                         .str.replace(",", ".", regex=False), errors="coerce")
    codes = rows[bar_col].astype(str).str.replace(r"\.0$", "", regex=True).str.replace(r"\D", "", regex=True).str.zfill(3)
    pop = pd.Series(vals.to_numpy(), index=codes.to_numpy())
    pop = pop[~pop.index.duplicated()]
    # Si los códigos no casan, se intenta por nombre (sin tildes ni mayúsculas)
    if pop.reindex(barrios["barrio_id"]).notna().sum() < len(barrios) / 2 and "barrio" in df.columns:
        key = lambda x: (x.astype(str).str.normalize("NFKD").str.encode("ascii", "ignore").str.decode("ascii")
                         .str.lower().str.replace(r"[^a-z]", "", regex=True))
        by_name = pd.Series(vals.to_numpy(), index=key(rows["barrio"]).to_numpy())
        by_name = by_name[~by_name.index.duplicated()]
        pop = pd.Series(by_name.reindex(key(barrios["nombre"])).to_numpy(), index=barrios["barrio_id"].to_numpy())
    found = pop.reindex(barrios["barrio_id"])
    print(f"  · Población encontrada para {found.notna().sum()} de {len(barrios)} barrios")
    return found


def main() -> int:
    barrios = load_barrios()
    barrios["poblacion"] = load_poblacion(barrios).to_numpy()
    if barrios["poblacion"].isna().all():
        barrios["poblacion"] = barrios.area / 1e6  # por km² si no hay población
    barrios["poblacion"] = barrios["poblacion"].fillna(barrios["poblacion"].median())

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

    PROCESSED.mkdir(parents=True, exist_ok=True)
    df.to_csv(PROCESSED / "indicadores_barrios.csv")

    # GeoJSON ligero para la web: geometría simplificada (~5 m) y 5 decimales
    web = barrios[["barrio_id", "geometry"]].merge(df.reset_index(), on="barrio_id")
    web["geometry"] = web.simplify(5, preserve_topology=True)
    web = web.to_crs("EPSG:4326")
    WEB.mkdir(parents=True, exist_ok=True)
    web.to_file(WEB / "barrios.geojson", driver="GeoJSON", COORDINATE_PRECISION=5)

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
    }
    (WEB / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2))

    print("\nCobertura por criterio (barrios con dato):")
    for c in CRITERIOS:
        print(f"  {c:11} {df[f'{c}_valor'].notna().sum():3d} / {len(df)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
