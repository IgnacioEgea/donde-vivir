"""Normalización de indicadores y puntuación global.

La misma lógica se replica en web/app.js (función `score`) para que el mapa
y el notebook den exactamente los mismos resultados.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

# Criterio → True si "más alto es mejor"
CRITERIOS = {
    "alquiler": False,
    "aire": False,
    "transporte": True,
    "ruido": False,
    "verde": True,
    "servicios": True,
}


# Criterios en los que lo primero vale más que lo último: pasar de 5 a 50 salidas
# por hora cambia la vida; pasar de 1.000 a 1.045, no. Se escalan sobre la raíz cuadrada
CON_RAIZ = {"transporte", "verde"}


def normalize(values: pd.Series, higher_is_better: bool,
              lower_q: float = 0.05, upper_q: float = 0.95, raiz: bool = False) -> pd.Series:
    """Lleva un indicador a 0-100 (100 = mejor).

    1. Recorta a los percentiles 5 y 95 para que un barrio atípico no aplaste al resto.
    2. Escala min-max a 0-100.
    3. Invierte si "más bajo es mejor".
    Con `raiz`, antes de escalar se toma la raíz cuadrada (rendimientos decrecientes).
    Los valores que faltan se quedan como NaN.
    """
    v = values.astype(float)
    if raiz:
        v = np.sqrt(v.clip(lower=0))
    lo, hi = v.quantile(lower_q), v.quantile(upper_q)
    if not np.isfinite(lo) or not np.isfinite(hi) or hi == lo:
        out = pd.Series(np.where(v.notna(), 50.0, np.nan), index=v.index)
    else:
        out = (v.clip(lo, hi) - lo) / (hi - lo) * 100
    return out if higher_is_better else 100 - out


def score(normalized: pd.DataFrame, weights: dict[str, int]) -> pd.Series:
    """Encaje: media ponderada de los indicadores que castiga los puntos flacos.

    Se promedian las raíces cuadradas y el resultado se eleva al cuadrado (media
    de potencia 1/2): encaje = (Σ w·√n / Σ w)². Si todos los criterios valen lo
    mismo da ese valor; cuanto más desiguales, más baja respecto a la media
    normal. Con la media normal, los pueblos sin apenas transporte ni servicios
    copaban los primeros puestos porque el aire y el verde lo compensaban todo.

    weights: criterio → 0 (no me importa), 1 (poco), 2 (bastante), 3 (muy importante).
    Si todos los pesos son 0 se usan pesos iguales. Un indicador que falta en
    un barrio no cuenta para ese barrio (se reparte su peso entre los demás).
    """
    cols = [c for c in CRITERIOS if c in normalized.columns]
    w = pd.Series({c: float(weights.get(c, 0)) for c in cols})
    if w.sum() == 0:
        w[:] = 1.0
    data = normalized[cols]
    mask = data.notna()
    num = (np.sqrt(data.fillna(0).clip(lower=0)) * w).sum(axis=1)
    den = (mask * w).sum(axis=1)
    return ((num / den.replace(0, np.nan)) ** 2).round(1)
