"""Prepara los Mapas Estratégicos de Ruido del MITECO para la Comunidad de Madrid.

La web del MITECO pide resolver un reto anti-robots para descargar los ZIP, así
que se bajan a mano (una vez) desde
https://www.miteco.gob.es/es/cartografia-y-sig/ide/descargas/calidad-y-evaluacion-ambiental/mer.html
los cuatro shapefiles Lden: aglomeraciones, carreteras, líneas ferroviarias y
aeropuertos.

Uso:
    python pipeline/prepare_ruido_mer.py ZIP [ZIP ...]   (o la carpeta que los contiene)

Escribe data/external/ruido_mer_cm.geojson: las zonas con Lden ≥ 65 dB fuera
de la capital (la capital usa su propio ráster), versionado y pequeño.

Los mapas vienen como **líneas isófonas** (55, 60, 65, 70, 75 dB), no como áreas,
y muchas están cortadas en tramos que no se tocan, así que no se pueden cerrar en
polígonos. En su lugar se clasifica una rejilla de 25 m: un punto está a 65 dB o
más si la isófona más cercana y la primera que se encuentra en dirección contraria
son ambas de 65 dB o más (es decir, si el punto queda entre dos líneas de ≥ 65).
Si las dos son de 65 justas, el punto puede estar en un valle (60-65) o en una
cresta: decide lo que hay al otro lado de la más cercana (si es más alto, valle).
"""

from __future__ import annotations

import re
import sys
import time
import zipfile
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import rasterio.features as rf
from scipy import ndimage
import shapely
from affine import Affine

sys.path.insert(0, str(Path(__file__).parent))
from indicators import CRS_M, _db_inferior  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
EXTERNAL = ROOT / "data" / "external"
CAPITAL = "28079"
UMBRAL = 65
CELDA = 25.0      # m, resolución de la rejilla
CERCA = 400.0     # m: solo se clasifican puntos a menos de esta distancia de una isófona ≥ 65
RAYO = 600.0      # m: longitud máxima de búsqueda en dirección contraria
TRAMO = 32        # vértices por tramo al trocear las líneas (acelera las búsquedas)


def _capas(origenes: list[Path]):
    """Shapefiles dentro de los ZIP, leídos sin descomprimir (el de aglomeraciones ocupa ~650 MB)."""
    zips = [z for o in origenes for z in (sorted(o.glob("*.zip")) if o.is_dir() else [o])]
    for z in zips:
        with zipfile.ZipFile(z) as f:
            for name in sorted(n for n in f.namelist() if n.lower().endswith(".shp")):
                yield z.name, f"/vsizip/{z.resolve()}/{name}"


def _trocear(lines: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Parte cada línea en tramos de TRAMO vértices. Devuelve (tramos, índice de la línea original)."""
    coords, idx = shapely.get_coordinates(lines, return_index=True)
    pos = np.arange(len(idx)) - np.searchsorted(idx, idx)          # posición del vértice en su línea
    n = np.bincount(idx, minlength=len(lines))[idx]
    chunk = pos // (TRAMO - 1)
    # el primer vértice de cada tramo (salvo el primero) se repite como último del anterior
    dup = (pos % (TRAMO - 1) == 0) & (pos > 0)
    c_all = np.concatenate([coords, coords[dup]])
    line_all = np.concatenate([idx, idx[dup]])
    chunk_all = np.concatenate([np.minimum(chunk, (n - 2) // (TRAMO - 1)), chunk[dup] - 1])
    key = line_all.astype(np.int64) * 1_000_000 + chunk_all
    order = np.lexsort((np.concatenate([pos, pos[dup]]), key))
    key, c_all, line_all = key[order], c_all[order], line_all[order]
    _, start, counts = np.unique(key, return_index=True, return_counts=True)
    ok = np.repeat(counts >= 2, counts)
    uniq = np.unique(key[ok], return_inverse=True)[1]
    tramos = shapely.linestrings(c_all[ok], indices=uniq)
    origen = line_all[ok][np.r_[0, np.flatnonzero(np.diff(uniq)) + 1]]
    return tramos, origen


def _primer_nivel(xy, u, tree, tramos, L, excluir):
    """Nivel de la primera isófona que corta un rayo de RAYO m desde xy en dirección u
    (sin contar el tramo `excluir`); NaN si no corta ninguna."""
    rayos = shapely.linestrings(np.stack([xy, xy + u * RAYO], axis=1))
    a, b = tree.query(rayos, predicate="intersects")
    ok = b != excluir[a]
    a, b = a[ok], b[ok]
    d = shapely.distance(shapely.points(xy[a]), tramos[b])
    order = np.lexsort((d, a))
    a, b = a[order], b[order]
    primero = np.r_[True, a[1:] != a[:-1]] if len(a) else np.array([], bool)
    out = np.full(len(xy), np.nan)
    out[a[primero]] = L[b[primero]]
    return out


def zonas_65(g: gpd.GeoDataFrame, col: str, region: gpd.GeoDataFrame, nombre: str):
    """Polígonos con Lden ≥ UMBRAL a partir de las isófonas de una capa."""
    t = time.time()
    g = g.explode(index_parts=False)
    g = g[g.geom_type == "LineString"]
    nivel = g[col].map(_db_inferior).to_numpy()
    tramos, origen = _trocear(g.geometry.to_numpy())
    L = nivel[origen]
    tree = shapely.STRtree(tramos)

    # Rejilla: celdas a menos de CERCA de una isófona ≥ 65, fuera de la capital
    bb = region.total_bounds
    x0, y0 = np.floor(bb[0] / CELDA) * CELDA, np.ceil(bb[3] / CELDA) * CELDA
    W, H = int(np.ceil((bb[2] - x0) / CELDA)), int(np.ceil((y0 - bb[1]) / CELDA))
    tr = Affine(CELDA, 0, x0, 0, -CELDA, y0)
    altas = tramos[L >= UMBRAL]
    if not len(altas):
        return None
    mask = rf.rasterize(((b, 1) for b in shapely.buffer(altas, CERCA, quad_segs=2)),
                        out_shape=(H, W), transform=tr, fill=0, dtype="uint8").astype(bool)
    capital = region[region["cumun"] == CAPITAL].union_all()
    resto = region[region["cumun"] != CAPITAL].union_all()
    resto_r = rf.rasterize([(resto, 1)], out_shape=(H, W), transform=tr, fill=0, dtype="uint8").astype(bool)
    mask &= resto_r
    rows, cols = np.nonzero(mask)
    xs, ys = x0 + (cols + 0.5) * CELDA, y0 - (rows + 0.5) * CELDA
    pts = shapely.points(xs, ys)

    # Isófona más cercana (nivel l1) y primera en dirección contraria (l2)
    (pi, li) = tree.query_nearest(pts, all_matches=False)
    l1 = L[li]
    xy = np.c_[xs[pi], ys[pi]]
    cerca = shapely.get_coordinates(shapely.shortest_line(pts[pi], tramos[li]))[1::2]
    u = xy - cerca
    norma = np.hypot(u[:, 0], u[:, 1])
    norma[norma == 0] = 1
    u /= norma[:, None]
    l2 = _primer_nivel(xy, u, tree, tramos, L, excluir=li)
    dentro = (l1 >= UMBRAL) & ((l2 >= UMBRAL) | np.isnan(l2))
    # Entre dos isófonas de 65 (o una sola) el punto puede estar en un valle (60-65)
    # o en una cresta (≥ 65): se mira qué hay al otro lado de la más cercana.
    duda = (l1 == UMBRAL) & ((l2 == UMBRAL) | np.isnan(l2))
    if duda.any():
        l0 = _primer_nivel(cerca[duda] - u[duda] * 1.0, -u[duda], tree, tramos, L, excluir=li[duda])
        dentro[duda] = np.isnan(l0) | (l0 < UMBRAL)

    raster = np.zeros((H, W), "uint8")
    raster[rows[pi[dentro]], cols[pi[dentro]]] = 1
    # Huecos sin ninguna celda clasificada (a más de CERCA de cualquier línea, en
    # mitad de una zona ruidosa): tienen el nivel de su borde, se rellenan
    huecos, n = ndimage.label(raster == 0)
    borde = np.unique(np.r_[huecos[0], huecos[-1], huecos[:, 0], huecos[:, -1]])
    con_dato = np.unique(huecos[mask & (raster == 0)])
    rellenar = np.setdiff1d(np.arange(1, n + 1), np.union1d(borde, con_dato))
    raster[np.isin(huecos, rellenar) & ~mask & resto_r] = 1
    polys = [shapely.geometry.shape(s) for s, v in rf.shapes(raster, mask=raster == 1, transform=tr) if v == 1]
    if not polys:
        return None
    zona = shapely.union_all(polys).difference(capital)
    print(f"  · {nombre}: {len(tramos):,} tramos, {len(pts):,} puntos, "
          f"{shapely.area(zona) / 1e6:.1f} km² ≥ {UMBRAL} dB ({time.time() - t:.0f} s)", flush=True)
    return zona


def main(origenes: list[Path]) -> int:
    region = gpd.read_file(EXTERNAL / "secciones_cm.geojson").to_crs(CRS_M)
    region["cumun"] = region["cumun"].astype(str).str.zfill(5)
    limite = region.union_all().buffer(50)
    partes = []
    for nombre, shp in _capas(origenes):
        if "aglomer" in nombre.lower() or "aglomer" in str(shp).lower():
            # Solo trae algunas ciudades (Alcalá, Getafe…; no Móstoles ni Alcorcón): usarlo
            # haría que esas parecieran más ruidosas que las demás. Todos los municipios se
            # miden igual: grandes carreteras, ferrocarriles y aeropuertos.
            print(f"  · {nombre}: se omite (cobertura desigual entre municipios)")
            continue
        crs = gpd.read_file(shp, rows=1).crs
        bbox = tuple(gpd.GeoSeries([limite], crs=CRS_M).to_crs(crs).total_bounds)
        g = gpd.read_file(shp, bbox=bbox)
        if g.empty:
            print(f"  · {nombre}: nada en la Comunidad")
            continue
        cols = [c for c in g.columns if c != "geometry" and g[c].map(_db_inferior).between(30, 90).mean() > 0.8]
        if not cols:
            print(f"  ! {nombre}: no encuentro la columna de dB en {list(g.columns)}")
            continue
        g = g.to_crs(CRS_M)
        if g.geom_type.str.contains("Polygon").all():  # por si algún mapa viene en áreas
            zona = g[g[cols[0]].map(_db_inferior) >= UMBRAL].buffer(0).union_all()
        else:
            zona = zonas_65(g, cols[0], region, nombre)
        if zona is not None and not zona.is_empty:
            fuente = re.sub(r"^([0-9a-f]{8}-)?(mer-)?|(_lden)?(\.zip)?$", "", nombre)
            partes.append(gpd.GeoDataFrame({"fuente": [fuente]}, geometry=[zona], crs=CRS_M))
    if not partes:
        sys.exit("No hay ninguna zona ≥ 65 dB: revisa los ZIP")
    todo = pd.concat(partes, ignore_index=True)
    todo["geometry"] = todo.intersection(limite).simplify(5, preserve_topology=True)
    todo["db_min"] = UMBRAL
    out = EXTERNAL / "ruido_mer_cm.geojson"
    todo.to_crs(4326).to_file(out, driver="GeoJSON", COORDINATE_PRECISION=6)
    print(f"✓ {out.relative_to(ROOT)} ({out.stat().st_size / 1e6:.1f} MB)")
    return 0


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    sys.exit(main([Path(a) for a in sys.argv[1:]]))
