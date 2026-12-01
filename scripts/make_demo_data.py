"""Genera datos de PRUEBA para desarrollar la web antes de tener los datos reales.

131 polígonos inventados (teselación de Voronoi alrededor del centro de Madrid)
con indicadores sintéticos que siguen patrones plausibles: el centro es más caro,
más ruidoso y mejor conectado; la periferia, más verde. No son datos reales.

    python scripts/make_demo_data.py
"""
import json
import sys
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
from shapely.geometry import MultiPoint, Point
from shapely.ops import voronoi_diagram

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "pipeline"))
from normalize import CRITERIOS, normalize  # noqa: E402

rng = np.random.default_rng(7)
CX, CY = 440500, 4474500  # Puerta del Sol aprox. (EPSG:25830)
N = 131

# Puntos más densos en el centro, dentro de una elipse de ~13 × 16 km
r = np.sqrt(rng.random(N)) ** 1.6
a = rng.random(N) * 2 * np.pi
pts = [Point(CX + 6500 * ri * np.cos(ai), CY + 8000 * ri * np.sin(ai)) for ri, ai in zip(r, a)]
outline = Point(CX, CY).buffer(1).simplify(0)
from shapely import affinity
outline = affinity.scale(Point(CX, CY).buffer(1000, 64), 6.8, 8.3)
cells = [c.intersection(outline) for c in voronoi_diagram(MultiPoint(pts), envelope=outline.buffer(5000)).geoms]
gdf = gpd.GeoDataFrame(geometry=cells, crs="EPSG:25830")
gdf = gdf[~gdf.is_empty].reset_index(drop=True)

c = gdf.representative_point()
dist = np.hypot(c.x - CX, c.y - CY) / 8000  # 0 centro → ~1 borde
noise = lambda s=1: rng.normal(0, s, len(gdf))

df = pd.DataFrame({
    "barrio_id": [f"{i:03d}" for i in range(1, len(gdf) + 1)],
    "nombre": [f"Barrio demo {i}" for i in range(1, len(gdf) + 1)],
    "distrito": [f"Distrito demo {1 + int(np.degrees(np.arctan2(y - CY, x - CX)) % 360 // 17.2)}" for x, y in zip(c.x, c.y)],
})
df["alquiler_valor"] = (22 - 9 * dist + noise(1.5)).clip(9, 28).round(2)
df["aire_valor"] = (38 - 18 * dist + noise(3)).clip(12, 48).round(1)
df["transporte_valor"] = (900 * np.exp(-3 * dist) + noise(40)).clip(5, None).round(1)
df["ruido_valor"] = (45 - 30 * dist + noise(6)).clip(2, 70).round(1)
df["verde_valor"] = (3 + 40 * dist ** 1.5 + np.abs(noise(6))).round(1)
df["servicios_valor"] = (70 - 35 * dist + noise(10)).clip(5, 100).round(1)
df["poblacion"] = (rng.integers(8000, 40000, len(df))).astype(int)
df["area_km2"] = (gdf.area / 1e6).round(3)
for crit, higher in CRITERIOS.items():
    df[f"{crit}_norm"] = normalize(df[f"{crit}_valor"], higher).round(1)

out = gpd.GeoDataFrame(df, geometry=gdf.geometry.simplify(20), crs="EPSG:25830").to_crs(4326)
web = Path(__file__).resolve().parent.parent / "web" / "data"
web.mkdir(parents=True, exist_ok=True)
out.to_file(web / "barrios-demo.geojson", driver="GeoJSON", COORDINATE_PRECISION=5)
meta = {
    "generado": "demo",
    "demo": True,
    "medias": {k: round(float(df[f"{k}_valor"].mean()), 2) for k in CRITERIOS},
    "fuentes": [],
}
(web / "meta-demo.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2))
print(f"{len(out)} barrios de prueba → {web / 'barrios-demo.geojson'}")
