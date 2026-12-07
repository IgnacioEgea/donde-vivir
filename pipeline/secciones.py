"""Secciones censales: la unidad de cálculo de todos los indicadores.

Cada indicador se calcula en las ~4.400 secciones censales de la Comunidad de
Madrid y después se agrega a la zona que ve la persona (uno de los 131 barrios
de la capital o uno de los 178 municipios restantes) con una media ponderada
por población. Así cada valor describe dónde vive la gente, no el término entero
(que en la sierra es sobre todo monte).

Ficheros que usa:
  data/external/secciones_cm.geojson        geometría 2021 (prepare_serpavi.py)
  data/raw/poblacion_secciones/*.csv        INE, Atlas de distribución de renta,
                                            indicadores demográficos (tabla 31105)
  data/raw/osm/residencial.geojson          suelo residencial (landuse=residential)
"""

from __future__ import annotations

from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd

from indicators import CRS_M, read_csv_any

CAPITAL = "28079"
EXTERNAL = Path(__file__).resolve().parent.parent / "data" / "external"
RESIDENCIAL_MIN_M2 = 5000  # por debajo, la sección no tiene suelo residencial cartografiado


def load_secciones(external: Path = EXTERNAL) -> gpd.GeoDataFrame:
    path = external / "secciones_cm.geojson"
    if not path.exists():
        raise SystemExit("Faltan las secciones: ejecuta pipeline/prepare_serpavi.py")
    secc = gpd.read_file(path).to_crs(CRS_M)
    for c, w in (("cusec", 10), ("cumun", 5), ("cudis", 7)):
        secc[c] = secc[c].astype(str).str.zfill(w)
    secc["geometry"] = secc.buffer(0)
    print(f"Secciones censales: {len(secc)} en {secc['cumun'].nunique()} municipios")
    return secc[["cusec", "cumun", "cudis", "nmun", "geometry"]]


def _num_es(s: pd.Series) -> pd.Series:
    """'2.126' → 2126 · '59,9' → 59.9 · '.' → NaN (formato de los CSV del INE)."""
    return pd.to_numeric(s.astype(str).str.replace(".", "", regex=False).str.replace(",", ".", regex=False),
                         errors="coerce")


def load_poblacion(secc: gpd.GeoDataFrame, raw: Path) -> pd.Series:
    """Población por sección del último año del INE, encajada en la geometría de 2021.

    El INE publica las secciones del año en curso y la geometría (la del SERPAVI)
    es de 2021: entre medias algunas secciones se dividen. Cuando una sección del
    INE no existe en 2021, su población se reparte entre las secciones de su
    mismo distrito censal en proporción a la población que ya tienen.
    """
    csv = next((raw / "poblacion_secciones").glob("*.csv"), None)
    if csv is None:
        raise SystemExit("Falta la población por sección (INE): ejecuta pipeline/download.py poblacion_secciones")
    df = read_csv_any(csv, sep=";", dtype=str)
    df.columns = [c.strip().lower() for c in df.columns]
    ind = next(c for c in df.columns if c.startswith("indicadores"))
    sec_col = next(c for c in df.columns if c.startswith("secciones"))
    per_col = next(c for c in df.columns if c.startswith("periodo"))
    val_col = df.columns[-1]
    df = df[(df[ind].str.strip() == "Población") & df[sec_col].notna() & (df[sec_col].str.strip() != "")]
    df = df.assign(v=_num_es(df[val_col]), cusec=df[sec_col].str.strip().str[:10])
    anio = df.dropna(subset=["v"])[per_col].max()
    df = df[df[per_col] == anio].dropna(subset=["v"])
    pop = df.groupby("cusec")["v"].sum()
    print(f"  · Población INE {anio}: {len(pop)} secciones, {pop.sum():,.0f} habitantes")

    base = pop.reindex(secc["cusec"]).to_numpy()
    out = pd.Series(base, index=secc["cusec"].to_numpy(), dtype=float)
    sobrante = pop[~pop.index.isin(out.index)]
    if len(sobrante):
        print(f"  · {len(sobrante)} secciones nuevas desde 2021 ({sobrante.sum():,.0f} hab.): "
              "se reparten en su distrito censal")
        cudis = pd.Series(secc["cudis"].to_numpy(), index=secc["cusec"].to_numpy())
        cumun = pd.Series(secc["cumun"].to_numpy(), index=secc["cusec"].to_numpy())
        for grupo, key in ((cudis, lambda c: c[:7]), (cumun, lambda c: c[:5])):
            pendientes = {}
            for c, v in sobrante.items():
                miembros = grupo.index[grupo == key(c)]
                if len(miembros) == 0:
                    pendientes[c] = v
                    continue
                w = out.reindex(miembros).fillna(0)
                w = w / w.sum() if w.sum() > 0 else pd.Series(1 / len(miembros), index=miembros)
                out.loc[miembros] = out.reindex(miembros).fillna(0) + v * w
            sobrante = pd.Series(pendientes, dtype=float)
            if sobrante.empty:
                break
        if len(sobrante):
            print(f"  ! {len(sobrante)} secciones sin municipio en la geometría: {sobrante.sum():,.0f} hab. sin asignar")
    faltan = out.isna().sum()
    if faltan:
        print(f"  ! {faltan} secciones de 2021 sin población: cuentan como 0 habitantes")
    return out.fillna(0).round(0)


def residencial(secc: gpd.GeoDataFrame, raw: Path) -> tuple[gpd.GeoSeries, pd.Series, gpd.GeoSeries]:
    """Suelo residencial de cada sección (OSM landuse=residential).

    Devuelve, por sección:
      - geometría residencial (o la sección entera si no hay suelo cartografiado)
      - superficie residencial en m² (NaN si no hay)
      - punto de referencia: dentro de la mayor mancha residencial (el pueblo),
        o el punto interior de la sección
    """
    idx = secc["cusec"].to_numpy()
    fallback_geom = gpd.GeoSeries(secc.geometry.to_numpy(), index=idx, crs=CRS_M)
    fallback_pt = gpd.GeoSeries(secc.geometry.representative_point().to_numpy(), index=idx, crs=CRS_M)
    path = raw / "osm" / "residencial.geojson"
    if not path.exists():
        print("  ! Sin suelo residencial de OSM: se usa la sección entera")
        return fallback_geom, pd.Series(np.nan, index=idx), fallback_pt
    res = gpd.read_file(path).to_crs(CRS_M)
    res = gpd.GeoDataFrame(geometry=res.buffer(0), crs=CRS_M)
    inter = gpd.overlay(secc[["cusec", "geometry"]], res, how="intersection", keep_geom_type=True)
    inter = inter.explode(index_parts=False)
    inter["a"] = inter.area
    area = inter.groupby("cusec")["a"].sum().reindex(idx)
    ok = area >= RESIDENCIAL_MIN_M2
    geom = inter.dissolve("cusec").geometry.reindex(idx)
    geom = gpd.GeoSeries(np.where(ok, geom, fallback_geom), index=idx, crs=CRS_M)
    mayor = inter.sort_values("a").groupby("cusec").tail(1).set_index("cusec").geometry.representative_point()
    pt = gpd.GeoSeries(np.where(ok, mayor.reindex(idx), fallback_pt), index=idx, crs=CRS_M)
    print(f"  · Suelo residencial en {int(ok.sum())} de {len(idx)} secciones")
    return geom, area.where(ok), pt


def zonas(secc: gpd.GeoDataFrame, barrios: gpd.GeoDataFrame) -> tuple[pd.Series, gpd.GeoDataFrame]:
    """Asigna cada sección a su zona y construye la capa de zonas.

    Zonas: los barrios de la capital (id del barrio) y el resto de municipios
    (id 'm' + código INE, p. ej. 'm28005' para Alcalá de Henares).
    """
    pts = gpd.GeoDataFrame({"cusec": secc["cusec"]}, geometry=secc.geometry.representative_point(), crs=CRS_M)
    capital = secc["cumun"].to_numpy() == CAPITAL
    j = gpd.sjoin_nearest(pts[capital], barrios[["barrio_id", "geometry"]], how="left")
    j = j[~j.index.duplicated()]
    zona = pd.Series("m" + secc["cumun"].to_numpy(), index=secc["cusec"].to_numpy())
    zona.loc[j["cusec"].to_numpy()] = j["barrio_id"].to_numpy()

    otros = secc[~capital].dissolve("cumun", as_index=False)[["cumun", "nmun", "geometry"]]
    municipios = gpd.GeoDataFrame({
        "barrio_id": "m" + otros["cumun"],
        "nombre": otros["nmun"].map(nombre_municipio),
        "distrito": "",
        "tipo_zona": "municipio",
    }, geometry=otros.geometry, crs=CRS_M)
    b = barrios.assign(tipo_zona="barrio")[["barrio_id", "nombre", "distrito", "tipo_zona", "geometry"]]
    capa = pd.concat([b, municipios], ignore_index=True)
    print(f"Zonas: {len(b)} barrios de la capital + {len(municipios)} municipios")
    return zona, gpd.GeoDataFrame(capa, geometry="geometry", crs=CRS_M)


def nombre_municipio(n: str) -> str:
    """'Acebeda, La' → 'La Acebeda' (así los escribe el INE)."""
    n = str(n).strip()
    if ", " in n:
        base, art = n.rsplit(", ", 1)
        if art.lower() in ("la", "el", "los", "las"):
            return f"{art} {base}"
    return n


def agregar(valores: pd.Series, peso: pd.Series, zona: pd.Series) -> pd.Series:
    """Media ponderada por población de las secciones de cada zona (ignora NaN)."""
    df = pd.DataFrame({"v": valores, "w": peso.reindex(valores.index).fillna(0), "z": zona.reindex(valores.index)})
    df = df.dropna(subset=["v", "z"])
    df["w"] = df["w"].clip(lower=0)
    g = df.assign(vw=df["v"] * df["w"]).groupby("z")
    num, den = g["vw"].sum(), g["w"].sum()
    media = num / den.replace(0, np.nan)
    # Zona sin población en ninguna sección con dato: media simple
    return media.fillna(g["v"].mean())
