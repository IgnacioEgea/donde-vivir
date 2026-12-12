"""Tipos de barrio (k-means) y barrios parecidos.

Agrupa los barrios con vivienda según sus seis puntuaciones 0-100 y, para cada
barrio, busca los tres más parecidos (distancia euclídea en ese mismo espacio).

Solo usa numpy para no añadir dependencias al pipeline. build.py lo llama al
final; también se puede ejecutar solo para actualizar los archivos de la web:

    python pipeline/clusters.py
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

from normalize import CRITERIOS

K_TIPOS = 5        # elegido en notebooks/01_eda_barrios.ipynb (sección 7)
N_PARECIDOS = 3
SEMILLA = 0
WEB = Path(__file__).resolve().parent.parent / "web" / "data"


def kmeans(X: np.ndarray, k: int, n_init: int = 30, iters: int = 300,
           seed: int = SEMILLA) -> tuple[np.ndarray, np.ndarray]:
    """k-means con inicialización k-means++; devuelve (etiquetas, centroides) de la mejor de n_init."""
    rng = np.random.default_rng(seed)
    best = (np.inf, None, None)
    for _ in range(n_init):
        cen = [X[rng.integers(len(X))]]
        for _ in range(1, k):
            d2 = np.min(((X[:, None, :] - np.array(cen)[None]) ** 2).sum(-1), axis=1)
            p = d2 / d2.sum() if d2.sum() > 0 else None  # puntos idénticos → al azar
            cen.append(X[rng.choice(len(X), p=p)])
        cen = np.array(cen, dtype=float)
        for _ in range(iters):
            lab = ((X[:, None, :] - cen[None]) ** 2).sum(-1).argmin(1)
            new = np.array([X[lab == j].mean(0) if (lab == j).any() else cen[j] for j in range(k)])
            if np.allclose(new, cen):
                break
            cen = new
        inertia = ((X - cen[lab]) ** 2).sum()
        if inertia < best[0]:
            best = (inertia, lab, cen)
    return best[1], best[2]


def tipos_y_parecidos(df: pd.DataFrame, k: int = K_TIPOS, n_parecidos: int = N_PARECIDOS):
    """df: índice barrio_id, columnas <criterio>_norm y baja_densidad.

    Devuelve (tipo por barrio, parecidos por barrio como "id,id,id", lista de tipos para meta.json).
    Los tipos se ajustan solo con barrios con vivienda; las zonas de baja densidad
    se asignan al centroide más cercano. Los tipos se numeran de más a menos
    transporte, para que el orden no dependa del azar.
    """
    cols = [f"{c}_norm" for c in CRITERIOS]
    X_all = df[cols].astype(float)
    X_all = X_all.fillna(X_all.mean()).fillna(50.0)  # criterio sin ningún dato → neutro
    hab = ~df["baja_densidad"].astype(bool)
    if not hab.any():  # caso degenerado (datos de prueba): se usan todos
        hab = pd.Series(True, index=df.index)
    X = X_all[hab].to_numpy()
    k = max(1, min(k, len(X)))

    lab, cen = kmeans(X, k)
    orden = np.argsort(-cen[:, CRITERIOS_IDX["transporte"]])
    cen = cen[orden]

    # Todos los barrios (también los de baja densidad) al centroide más cercano
    A = X_all.to_numpy()
    tipo = pd.Series(((A[:, None, :] - cen[None]) ** 2).sum(-1).argmin(1), index=df.index, name="tipo")

    # Parecidos: los más cercanos entre los barrios con vivienda
    ids_hab = X_all.index[hab]
    d = np.sqrt(((A[:, None, :] - X[None]) ** 2).sum(-1))
    parecidos = {}
    for i, bid in enumerate(df.index):
        cerca = [ids_hab[j] for j in np.argsort(d[i]) if ids_hab[j] != bid][:n_parecidos]
        parecidos[bid] = ",".join(cerca)

    meta = [{"id": int(j), "n": int((tipo[hab] == j).sum()),
             "centro": {c: round(float(cen[j, i]), 1) for i, c in enumerate(CRITERIOS)}}
            for j in range(k)]
    return tipo, pd.Series(parecidos, name="parecidos"), meta


CRITERIOS_IDX = {c: i for i, c in enumerate(CRITERIOS)}


def main() -> int:
    """Actualiza web/data/barrios.geojson y meta.json sin rehacer el resto del pipeline."""
    gj = json.loads((WEB / "barrios.geojson").read_text())
    props = pd.DataFrame([f["properties"] for f in gj["features"]]).set_index("barrio_id")
    tipo, parecidos, meta_tipos = tipos_y_parecidos(props)
    for f in gj["features"]:
        bid = f["properties"]["barrio_id"]
        f["properties"]["tipo"] = int(tipo[bid])
        f["properties"]["parecidos"] = parecidos[bid]
    (WEB / "barrios.geojson").write_text(json.dumps(gj, ensure_ascii=False, separators=(",", ":")))
    meta = json.loads((WEB / "meta.json").read_text())
    meta["tipos"] = meta_tipos
    (WEB / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2))
    for t in meta_tipos:
        print(t)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
