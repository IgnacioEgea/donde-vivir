"""Une todas las fuentes por barrio y genera los datos de la web.

Uso:
    python pipeline/build.py

Lee data/raw/ (lo que hayan descargado download.py y osm.py) y escribe:
  - data/processed/indicadores_barrios.csv   tabla completa para el notebook
  - web/data/barrios.geojson                 geometrías simplificadas + indicadores
  - web/data/meta.json                       fuentes, fechas y medias de la ciudad
  - web/data/transporte.json                 líneas, estaciones y conexiones directas de cada zona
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
import secciones as sec  # noqa: E402
import transporte_detalle as td  # noqa: E402
from clusters import tipos_y_parecidos  # noqa: E402
from normalize import CON_RAIZ, CRITERIOS, normalize  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
RAW = ROOT / "data" / "raw"
PROCESSED = ROOT / "data" / "processed"
WEB = ROOT / "web" / "data"
COBERTURA_MINIMA = 0.5  # fracción de zonas con dato por criterio para publicar
# Umbral propio por criterio, si alguno lo necesita algún día
COBERTURA_MINIMA_CRITERIO: dict[str, float] = {}
DENSIDAD_MINIMA = 500  # hab/km² de suelo residencial; por debajo, la zona no entra en el top 5


def publicado() -> gpd.GeoDataFrame | None:
    """Última versión publicada de las zonas (web/data/barrios.geojson), si existe."""
    path = WEB / "barrios.geojson"
    return gpd.read_file(path).to_crs(ind.CRS_M) if path.exists() else None


def load_barrios() -> gpd.GeoDataFrame:
    shp = next((RAW / "barrios").rglob("*.shp"), None)
    if shp is None:
        # El geoportal a veces rechaza la descarga. Los límites no cambian: valen los publicados
        prev = publicado()
        if prev is None or "tipo_zona" not in prev:
            sys.exit("Faltan los barrios: ejecuta antes pipeline/download.py barrios")
        out = prev.loc[prev["tipo_zona"] == "barrio", ["barrio_id", "nombre", "distrito", "geometry"]].reset_index(drop=True)
        print(f"Barrios: {len(out)} (límites ya publicados: el geoportal no responde)")
        return out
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


def main() -> int:
    barrios = load_barrios()
    secc = sec.load_secciones(RAW.parent / "external")
    pop = sec.load_poblacion(secc, RAW)
    res_geom, res_area, punto = sec.residencial(secc, RAW)
    zona, capa = sec.zonas(secc, barrios)

    # Las secciones son la unidad de cálculo (ver secciones.py)
    S = gpd.GeoDataFrame({
        "barrio_id": secc["cusec"].to_numpy(),
        "cumun": secc["cumun"].to_numpy(),
        "poblacion": pop.reindex(secc["cusec"]).to_numpy(),
        "punto": punto.reindex(secc["cusec"]).to_numpy(),
        "residencial": res_geom.reindex(secc["cusec"]).to_numpy(),
    }, geometry=secc.geometry.to_numpy(), crs=ind.CRS_M)
    S = S.set_index(S["barrio_id"].to_numpy())
    empty = pd.Series(np.nan, index=S["barrio_id"], dtype=float)

    def safe(name, fn, fallback):
        """Un indicador que falla no detiene el resto: queda como 'sin datos'."""
        print(f"→ {name}")
        try:
            return fn(S, RAW)
        except Exception as exc:
            print(f"  ✗ {name}: {type(exc).__name__}: {exc}")
            return fallback

    alquiler = safe("Alquiler", ind.alquiler, empty)
    aire, aire_dist = safe("Aire", ind.aire, (empty, empty))
    ruido = safe("Ruido", ind.ruido, empty)
    transporte = safe("Transporte", ind.transporte, empty)
    verde = safe("Verde", ind.verde, empty)
    serv = safe("Servicios", ind.servicios_por_categoria, pd.DataFrame(index=S["barrio_id"]))

    peso = pd.Series(S["poblacion"].to_numpy(), index=S["barrio_id"].to_numpy())
    ids = S["barrio_id"].to_numpy()

    def agg(v):
        """Agrega un valor por sección a zonas. Alinea por código de sección si lo trae."""
        if isinstance(v, pd.Series) and v.index.isin(ids).all() and len(v):
            v = v.astype(float).reindex(ids)
        else:
            v = pd.Series(np.asarray(v, dtype=float), index=ids)
        return sec.agregar(v.replace([np.inf, -np.inf], np.nan), peso, zona)

    df = capa.drop(columns="geometry").set_index("barrio_id")
    df["poblacion"] = peso.groupby(zona.reindex(peso.index).to_numpy()).sum().reindex(df.index).fillna(0).round(0)
    df["area_km2"] = (capa.set_index("barrio_id").area / 1e6).round(3)
    # Densidad que vive el habitante medio: habitantes por km² de suelo residencial
    # de su sección (o de la sección entera si no hay suelo residencial cartografiado).
    # Zonas por debajo del umbral: monte, parques, aeropuerto… no entran en el top 5
    area_res = res_area.reindex(S["barrio_id"]).fillna(pd.Series(S.area.to_numpy(), index=S["barrio_id"].to_numpy()))
    dens_s = peso / (area_res / 1e6).replace(0, np.nan)
    df["densidad_hab_km2"] = agg(dens_s).reindex(df.index).round(0)
    df["baja_densidad"] = (df["densidad_hab_km2"].fillna(0) < DENSIDAD_MINIMA) | (df["poblacion"] <= 0)
    print(f"Zonas de baja densidad (< {DENSIDAD_MINIMA} hab/km² residencial): "
          f"{', '.join(df.loc[df['baja_densidad'], 'nombre']) or 'ninguna'}")
    raw_cols = {"alquiler": alquiler, "aire": aire, "ruido": ruido,
                "transporte": transporte, "verde": verde}
    for k, v in raw_cols.items():
        df[f"{k}_valor"] = agg(v).reindex(df.index).round(2)
    # El mapa de ruido de la capital es de 2021 y no cambia: si el geoportal no lo sirve,
    # se mantiene el valor ya publicado de cada barrio, calculado con ese mismo mapa
    prev = publicado()
    if prev is not None and "ruido_valor" in prev:
        falta = df["ruido_valor"].isna() & (df["tipo_zona"] == "barrio")
        if falta.any():
            df.loc[falta, "ruido_valor"] = prev.set_index("barrio_id")["ruido_valor"].reindex(df.index[falta])
            print(f"  · Ruido: {int(falta.sum())} barrios conservan el valor publicado del mapa de 2021")
    # Donde al mapa del MITECO le falta una autovía, lo medido es un mínimo: la web lo avisa.
    # No se borra el valor: sin él, la nota de esas zonas bajaría 6-11 puntos, mucho más que
    # lo que pesa el tramo que falta
    df["ruido_falta"] = ind.autovias_sin_mapa(RAW.parent / "external").reindex(df.index)
    print(f"  · Ruido: {int(df['ruido_falta'].notna().sum())} municipios con dato incompleto (falta una autovía en el mapa oficial)")
    df["aire_dist_estacion_m"] = agg(aire_dist).reindex(df.index).round(0)
    serv_z = pd.DataFrame({c: agg(serv[c]).reindex(df.index) for c in serv.columns})
    for c in serv_z.columns:
        df[f"serv_{c}"] = serv_z[c].round(2)
    # Ocio y servicios: cada categoría se escala por separado entre zonas; el día a día
    # (súper, farmacia, colegio…) y el ocio (restaurantes, cultura, deporte…) pesan la mitad
    bloques = []
    for bloque in (ind.DIA_A_DIA, ind.OCIO):
        cats = [normalize(serv_z[c], True, raiz=True) for c in bloque if c in serv_z.columns]
        if cats:
            bloques.append(pd.concat(cats, axis=1).mean(axis=1))
    df["servicios_valor"] = pd.concat(bloques, axis=1).mean(axis=1).round(1) if bloques else np.nan

    for crit, higher in CRITERIOS.items():
        df[f"{crit}_norm"] = normalize(df[f"{crit}_valor"], higher, raiz=crit in CON_RAIZ).round(1)

    # Tipos de barrio (k-means) y los 3 barrios más parecidos a cada uno
    tipo, parecidos, meta_tipos = tipos_y_parecidos(df)
    df["tipo"], df["parecidos"] = tipo, parecidos

    PROCESSED.mkdir(parents=True, exist_ok=True)
    df.to_csv(PROCESSED / "indicadores_barrios.csv")

    # GeoJSON ligero para la web: geometría simplificada (~5 m) y 5 decimales
    web = capa[["barrio_id", "geometry"]].merge(df.reset_index(), on="barrio_id")
    # Los municipios son grandes: se simplifican más que los barrios. Antes se quitan los huecos
    # diminutos que deja la unión de secciones: rompen el triangulado de MapLibre (triángulo en Getafe)
    web["geometry"] = [sin_huecos(g).simplify(25 if t == "municipio" else 5, preserve_topology=True)
                       for g, t in zip(web.geometry, web["tipo_zona"])]
    # Punto interior para colocar etiquetas y marcadores (el centroide puede caer fuera)
    pts = web.representative_point().to_crs("EPSG:4326")
    web["label_lon"], web["label_lat"] = pts.x.round(5), pts.y.round(5)
    web = web.to_crs("EPSG:4326")
    WEB.mkdir(parents=True, exist_ok=True)
    web.to_file(WEB / "barrios.geojson", driver="GeoJSON", COORDINATE_PRECISION=5)
    # Trenes, metro y autobuses de cada zona, para la ficha (archivo aparte: se carga al abrirla)
    try:
        detalle = td.detalle(S, RAW, zona, peso)
        (WEB / "transporte.json").write_text(json.dumps(detalle, ensure_ascii=False, separators=(",", ":")))
        print(f"→ Detalle de transporte: {len(detalle['zonas'])} zonas")
    except Exception as exc:  # la web funciona sin este detalle: no se para la publicación
        print(f"  ✗ Detalle de transporte: {type(exc).__name__}: {exc}")
    if "distrito" in web.columns:
        # Contornos de los distritos de la capital (los municipios no tienen)
        distritos(web[web["tipo_zona"] == "barrio"]).to_file(WEB / "distritos.geojson", driver="GeoJSON", COORDINATE_PRECISION=5)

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
    # Si falla una fuente, mejor no publicar: sin datos en más de la mitad de las
    # zonas, el criterio engañaría (la ejecución falla y el bot no sube nada)
    incompletos = [c for c in CRITERIOS if df[f"{c}_valor"].notna().mean() < COBERTURA_MINIMA_CRITERIO.get(c, COBERTURA_MINIMA)]
    if incompletos:
        print(f"\n✗ Cobertura insuficiente en: {', '.join(incompletos)}. No se publican estos datos.")
        return 1
    return 0


def sin_huecos(geom, min_m2: float = 10_000, min_ancho_m: float = 20):
    """Quita los huecos interiores pequeños (< `min_m2`) o en forma de rendija (ancho medio
    < `min_ancho_m`, medido como 2·área/perímetro). CRS en metros. Los enclaves reales se mantienen."""
    from shapely.geometry import MultiPolygon, Polygon

    def es_real(r) -> bool:
        h = Polygon(r)
        return h.area >= min_m2 and 2 * h.area / h.length >= min_ancho_m

    def limpia(p: Polygon) -> Polygon:
        return Polygon(p.exterior, [r for r in p.interiors if es_real(r)])

    if geom is None or geom.is_empty:
        return geom
    if geom.geom_type == "Polygon":
        return limpia(geom)
    if geom.geom_type == "MultiPolygon":
        return MultiPolygon([limpia(p) for p in geom.geoms])
    return geom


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
