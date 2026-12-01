"""Imprime un resumen de lo descargado en data/raw/ para revisar formatos.

Uso:
    python pipeline/inspect_raw.py

Sirve para ajustar el pipeline cuando una fuente cambia de estructura: muestra
columnas y primeras filas de cada CSV, campos de cada shapefile, metadatos de
cada ráster y los enlaces descubiertos en las fuentes sin URL fija.
"""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

RAW = Path(__file__).resolve().parent.parent / "data" / "raw"


def read_head(path: Path, n: int = 3) -> str:
    raw = path.read_bytes()[:4000]
    for enc in ("utf-8-sig", "latin-1"):
        try:
            text = raw.decode(enc)
            return f"[{enc}]\n" + "\n".join(text.splitlines()[:n + 1])
        except UnicodeDecodeError:
            continue
    return "(no se pudo decodificar)"


def main() -> None:
    for path in sorted(RAW.rglob("*")):
        if path.is_dir() or path.name in ("manifest.json", ".gitkeep"):
            continue
        rel = path.relative_to(RAW)
        suffix = path.suffix.lower()
        if suffix in (".csv", ".txt") and "gtfs" not in str(rel):
            print(f"\n=== {rel} ({path.stat().st_size / 1e6:.1f} MB)\n{read_head(path)}")
        elif suffix == ".shp":
            import geopandas as gpd
            g = gpd.read_file(path, rows=3)
            print(f"\n=== {rel}\nCRS: {g.crs}\n{g.drop(columns='geometry').head(3).to_string()}")
        elif suffix in (".tif", ".tiff"):
            import numpy as np
            import rasterio
            with rasterio.open(path) as src:
                arr = src.read(1, out_shape=(1, min(src.height, 500), min(src.width, 500)))
                vals = np.unique(arr)
                print(f"\n=== {rel}\nCRS: {src.crs} · {src.width}×{src.height} · {src.dtypes[0]} · "
                      f"nodata={src.nodata} · celda={src.res}\nvalores (muestra): {vals[:25]}")
        elif suffix == ".zip" and "gtfs" in str(rel):
            import zipfile
            with zipfile.ZipFile(path) as z:
                print(f"\n=== {rel}: {', '.join(z.namelist())}")

    # Población: qué indicadores hay en el Panel
    pob = next((RAW / "poblacion").glob("*.csv"), None)
    if pob:
        df = pd.read_csv(pob, sep=None, engine="python", encoding="utf-8-sig", nrows=200000)
        print(f"\n=== Panel de indicadores: columnas {list(df.columns)}")
        for col in df.columns:
            if "indicador" in col.lower():
                vals = df[col].dropna().astype(str).unique()
                pobl = [v for v in vals if "oblaci" in v.lower() or "habitantes" in v.lower()][:40]
                viv = [v for v in vals if any(k in v.lower() for k in ("alquiler", "vivienda", "precio", "renta"))][:40]
                print(f"  {col}: {len(vals)} valores\n    población: {pobl}\n    vivienda/precio: {viv}")
        if "cod_barrio" in df.columns:
            print(f"  cod_barrio (muestra): {df['cod_barrio'].dropna().astype(str).unique()[:15].tolist()}")

    manifest = RAW / "manifest.json"
    if manifest.exists():
        m = json.loads(manifest.read_text())
        for sid, e in m.get("fuentes", {}).items():
            links = e.get("enlaces_descubiertos") or []
            if links:
                interesting = [l for l in links if any(k in l.lower() for k in ("secci", "serpavi", "alquiler"))]
                print(f"\n=== Enlaces descubiertos en {sid}: {len(links)}; relevantes:")
                for l in (interesting or links)[:30]:
                    print(f"  {l}")


if __name__ == "__main__":
    main()
