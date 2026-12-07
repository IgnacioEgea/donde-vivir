"""Extrae de los ficheros del SERPAVI los datos de alquiler de la Comunidad de Madrid por sección censal.

La web del Ministerio rechaza las descargas automáticas, así que los dos ficheros
se bajan a mano desde https://www.mivau.gob.es/vivienda/alquila-bien-es-tu-derecho/serpavi:

  - "BD Sistema Estatal Índices de Alquiler de Vivienda" (Excel, ~70 MB)
  - "Secciones censales" (zip con el shapefile de secciones del INE, 2021)

Uso:
    python pipeline/prepare_serpavi.py RUTA_EXCEL RUTA_ZIP

Escribe en data/external/ (versionado en git, son ficheros pequeños):
  - serpavi_cm_secciones.csv     un registro por sección censal de la Comunidad
  - serpavi_cm_municipios.csv    lo mismo por municipio (respaldo de secciones sin dato)
  - secciones_cm.geojson         geometría de las secciones (EPSG:4326), con
                                 municipio (cumun, nmun) y distrito (cudis)

Indicadores del SERPAVI (sufijo _AA = año):
  BI_ALVHEPCO_TVC / TVU   viviendas en alquiler (colectiva / unifamiliar)
  ALQM2_LV_M_VC / VU      alquiler mensual mediano por m² (€/m²·mes)
  ALQM2_LV_25 / 75        percentiles 25 y 75
  ALQTBID12_M_VC / VU     alquiler mensual mediano de toda la vivienda (€/mes)
"""

from __future__ import annotations

import sys
import tempfile
import zipfile
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "data" / "external"
PROVINCIA = "28"  # Comunidad de Madrid (provincia uniprovincial)


def latest_year(columns) -> int:
    years = [int(c[-2:]) for c in columns if c.startswith("ALQM2_LV_M_VC_")]
    return max(years)


def combine(a: pd.Series, wa: pd.Series, b: pd.Series, wb: pd.Series) -> pd.Series:
    """Media ponderada de dos medianas (colectiva y unifamiliar) por nº de viviendas."""
    wa = wa.where(a.notna(), 0).fillna(0)
    wb = wb.where(b.notna(), 0).fillna(0)
    total = wa + wb
    out = (a.fillna(0) * wa + b.fillna(0) * wb) / total.replace(0, np.nan)
    return out


def tabla(df: pd.DataFrame, yy: int, key: str, key_col: str, width: int) -> pd.DataFrame:
    num = lambda c: pd.to_numeric(df.get(f"{c}_{yy}"), errors="coerce")
    n_vc, n_vu = num("BI_ALVHEPCO_TVC"), num("BI_ALVHEPCO_TVU")
    out = pd.DataFrame({
        key: df[key_col].astype(str).str.split(".").str[0].str.zfill(width),
        "anio": 2000 + yy,
        "n_viviendas": (n_vc.fillna(0) + n_vu.fillna(0)).astype(int),
        "mediana_eur_m2": combine(num("ALQM2_LV_M_VC"), n_vc, num("ALQM2_LV_M_VU"), n_vu).round(2),
        "p25_eur_m2": combine(num("ALQM2_LV_25_VC"), n_vc, num("ALQM2_LV_25_VU"), n_vu).round(2),
        "p75_eur_m2": combine(num("ALQM2_LV_75_VC"), n_vc, num("ALQM2_LV_75_VU"), n_vu).round(2),
        "mediana_eur_mes": combine(num("ALQTBID12_M_VC"), n_vc, num("ALQTBID12_M_VU"), n_vu).round(0),
    })
    # Serie histórica del €/m² (vivienda colectiva) para el notebook
    for y in range(11, yy + 1):
        col = f"ALQM2_LV_M_VC_{y:02d}"
        if col in df:
            out[f"eur_m2_vc_20{y:02d}"] = pd.to_numeric(df[col], errors="coerce").round(2).to_numpy()
    return out


def main(xlsx: Path, zip_path: Path) -> int:
    print(f"Leyendo {xlsx.name}…")
    sec = pd.read_excel(xlsx, sheet_name="Secciones censales", dtype={"CPRO": str, "CUMUN": str, "CUSEC": str})
    sec = sec[sec["CPRO"].astype(str).str.zfill(2) == PROVINCIA].copy()
    mun = pd.read_excel(xlsx, sheet_name="Municipios", dtype={"CPRO": str, "CUMUN": str})
    mun = mun[mun["CPRO"].astype(str).str.zfill(2) == PROVINCIA].copy()
    yy = latest_year(sec.columns)
    print(f"  {len(sec)} secciones y {len(mun)} municipios · último año con datos: 20{yy}")
    out = tabla(sec, yy, "cusec", "CUSEC", 10)
    out_mun = tabla(mun, yy, "cumun", "CUMUN", 5)
    print(f"  con dato de alquiler: {out['mediana_eur_m2'].notna().sum()} secciones, "
          f"{out_mun['mediana_eur_m2'].notna().sum()} municipios")

    with tempfile.TemporaryDirectory() as tmp:
        with zipfile.ZipFile(zip_path) as z:
            z.extractall(tmp)
        shp = next(Path(tmp).rglob("*.shp"))
        secc = gpd.read_file(shp, where=f"CPRO = '{PROVINCIA}'")
    secc = secc[["CUSEC", "CUMUN", "CUDIS", "NMUN", "geometry"]].rename(columns=str.lower)
    secc["cusec"] = secc["cusec"].astype(str).str.zfill(10)
    secc = secc.to_crs("EPSG:25830")
    secc["geometry"] = secc.simplify(5, preserve_topology=True)
    secc = secc.to_crs("EPSG:4326")
    print(f"  {len(secc)} secciones con geometría")

    OUT.mkdir(parents=True, exist_ok=True)
    out.to_csv(OUT / "serpavi_cm_secciones.csv", index=False)
    out_mun.to_csv(OUT / "serpavi_cm_municipios.csv", index=False)
    secc.to_file(OUT / "secciones_cm.geojson", driver="GeoJSON", COORDINATE_PRECISION=5)
    missing = set(out["cusec"]) - set(secc["cusec"])
    if missing:
        print(f"  ! {len(missing)} secciones del Excel sin geometría (p. ej. {sorted(missing)[:3]})")
    print(f"Escrito en {OUT.relative_to(ROOT)}/")
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    sys.exit(main(Path(sys.argv[1]), Path(sys.argv[2])))
