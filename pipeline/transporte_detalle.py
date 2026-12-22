"""Detalle del transporte de cada zona: qué trenes, metros y autobuses hay y adónde llevan.

El criterio de transporte resume todo en un número (salidas por hora); aquí se guarda
lo que hay detrás, para enseñarlo en la ficha de la web:

  - salidas por hora de cada modo (cercanías, metro, metro ligero, bus urbano, interurbano)
  - líneas que pasan a pie de casa, de más a menos vecinos cubiertos
  - estaciones de tren y metro cercanas
  - conexiones directas (sin transbordo) con los intercambiadores de la capital y minutos

Las distancias a pie son las del criterio: 500 m para el autobús y 800 m para el tren.
"""

from __future__ import annotations

from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd

import indicators as ind

MODOS = {"gtfs_cercanias": "cercanias", "gtfs_metro": "metro", "gtfs_metro_ligero": "ligero",
         "gtfs_emt": "bus", "gtfs_urbanos": "bus", "gtfs_interurbanos": "interurbano"}
FERROCARRIL = ("cercanias", "metro", "ligero")
COBERTURA_LINEA = 0.05    # una línea cuenta si la tiene a pie al menos el 5 % de los vecinos
COBERTURA_DIRECTO = 0.25  # una conexión directa, si la tiene al menos el 25 %
MAX_LINEAS, MAX_ESTACIONES, MAX_DIRECTOS = 14, 6, 4
RADIO_NODO = 350  # m entre la parada y el intercambiador

# Grandes nodos de la capital (lon, lat): desde cualquiera se llega al resto en metro
NODOS = {
    "Sol": (-3.7035, 40.4168), "Atocha": (-3.6892, 40.4066), "Nuevos Ministerios": (-3.6923, 40.4462),
    "Chamartín": (-3.6826, 40.4721), "Moncloa": (-3.7192, 40.4349), "Príncipe Pío": (-3.7203, 40.4210),
    "Plaza de Castilla": (-3.6892, 40.4669), "Avenida de América": (-3.6775, 40.4381),
    "Plaza Elíptica": (-3.7183, 40.3853), "Méndez Álvaro": (-3.6783, 40.3954),
    "Conde de Casal": (-3.6690, 40.4078), "Legazpi": (-3.6952, 40.3912), "Aluche": (-3.7609, 40.3857),
}


def _puntos(df: pd.DataFrame, lon: str, lat: str) -> gpd.GeoDataFrame:
    return gpd.GeoDataFrame(df, geometry=gpd.points_from_xy(df[lon].astype(float), df[lat].astype(float)),
                            crs="EPSG:4326").to_crs(ind.CRS_M)


def minutos_a_nodos(zip_path: Path) -> pd.DataFrame:
    """Minutos de cada parada a cada nodo sin cambiar de línea: stop_id, route_id, nodo, min.

    Usa los viajes que circulan en hora punta (7-9 h) y se queda con la mediana.
    """
    _, _, _, _, st, freq = ind._viajes_activos(zip_path, 0, 0)
    st = st.assign(s=ind._secs(st["departure_time"])).dropna(subset=["s"])
    punta = st.loc[st["s"].between(7 * 3600, 9 * 3600), "trip_id"].unique()
    st = st[st["trip_id"].isin(punta) | st["trip_id"].isin(freq["trip_id"])]
    paradas = _puntos(ind._read_gtfs(zip_path, "stops.txt", usecols=["stop_id", "stop_lat", "stop_lon"]),
                      "stop_lon", "stop_lat")
    nodos = _puntos(pd.DataFrame([(n, *xy) for n, xy in NODOS.items()], columns=["nodo", "lon", "lat"]), "lon", "lat")
    nodos["geometry"] = nodos.buffer(RADIO_NODO)
    en_nodo = gpd.sjoin(paradas[["stop_id", "geometry"]], nodos[["nodo", "geometry"]], predicate="within")
    llega = st.merge(en_nodo[["stop_id", "nodo"]], on="stop_id")[["trip_id", "nodo", "s"]]
    partes = []
    for nodo, g in llega.groupby("nodo"):
        # Última pasada del viaje por el nodo: vale también para las líneas circulares
        fin = g.groupby("trip_id")["s"].max()
        t = st[st["trip_id"].isin(fin.index)]
        dif = (t["trip_id"].map(fin) - t["s"]) / 60
        t = t.assign(min=dif)[dif > 0]
        partes.append(t.groupby(["stop_id", "route_id"], as_index=False)["min"].median().assign(nodo=nodo))
    return pd.concat(partes) if partes else pd.DataFrame(columns=["stop_id", "route_id", "nodo", "min"])


def _cobertura(df: pd.DataFrame, claves: list[str], peso: pd.Series, zona: pd.Series) -> pd.Series:
    """Fracción de los vecinos de cada zona que tiene a pie cada valor de `claves`."""
    u = df[["barrio_id", *claves]].drop_duplicates()
    u = u.assign(z=u["barrio_id"].map(zona), w=u["barrio_id"].map(peso))
    total = peso.groupby(zona.reindex(peso.index)).sum()
    c = u.groupby(["z", *claves])["w"].sum()
    return c / total.reindex(c.index.get_level_values(0)).to_numpy()


def _nombre_linea(modo: str, corto) -> str:
    n = str(corto).strip()
    return n.replace("C", "C-", 1) if modo == "cercanias" and n[:1] == "C" and n[1:2].isdigit() else n


# El GTFS de Metro escribe las estaciones en mayúsculas y sin tildes
TILDES = {p.lower(): p for p in """Alcorcón Ángel Ángeles América Antón Martín Álvarez Álvaro Argüelles Aviación Bambú Batán Bélgica Bernabéu
Chamartín Colón Concepción Cristóbal Darío Elíptica Estación Fermín García Gran Vía Guzmán Hernández Ibáñez Ilustración Jardín Joaquín Julián
Lavapiés León Leganés López Lucía Marañón Marqués Martínez Menéndez Méndez Móstoles Núñez Ópera Pacífico Pío Pirámides Príncipe República
Ríos Rodríguez Rubén Sofía Tetuán Velázquez Vicálvaro Vilumbrales Católicos Ascao Sáinz María Comunicación""".split()}
SIN_TILDE = {ind._sin_tildes(k): v for k, v in TILDES.items()}
PARTICULAS = {"DE", "DEL", "LA", "LAS", "LOS", "EL", "Y"}
ROMANOS = {"II", "XII", "XIII", "XXI", "T4", "T1-T2-T3"}


def _nombre_estacion(n: str) -> str:
    n = str(n).strip()
    if not n.isupper():
        return n

    def palabra(i: int, w: str) -> str:
        if w in ROMANOS:
            return w
        if i and w in PARTICULAS:
            return w.lower()
        return "O'Donnell" if w == "ODONNELL" else SIN_TILDE.get(ind._sin_tildes(w), w.capitalize())
    return " ".join("-".join(palabra(i + j, x) for j, x in enumerate(w.split("-"))) if w not in ROMANOS else w
                    for i, w in enumerate(n.split()))


def detalle(S: gpd.GeoDataFrame, raw: Path, zona: pd.Series, peso: pd.Series) -> dict:
    """S: secciones con `barrio_id` (código de sección) y `punto`; zona y peso, por sección."""
    peso = peso.clip(lower=0).fillna(0) + 1e-3  # zonas sin población: todas las secciones igual
    salidas, directos = [], []
    for d in sorted(raw.glob("gtfs_*")):
        z = next(d.glob("*.zip"), None)
        modo = MODOS.get(d.name)
        if not z or not modo:
            continue
        try:
            sal = ind.salidas_por_linea(z)
            sal["modo"] = modo
            sal["linea"] = [_nombre_linea(modo, x) for x in sal["route_short_name"].fillna(sal["route_id"])]
            salidas.append(sal)
            m = minutos_a_nodos(z)
            directos.append(m.merge(sal[["stop_id", "route_id", "linea", "modo"]], on=["stop_id", "route_id"])
                            .assign(fuente=d.name))
        except Exception as exc:
            print(f"  ! Detalle {d.name}: {type(exc).__name__}: {exc}")
    if not salidas:
        raise ValueError("no hay ningún GTFS utilizable")

    paradas = _puntos(pd.concat(salidas, ignore_index=True), "stop_lon", "stop_lat")
    puntos = gpd.GeoDataFrame({"barrio_id": S["barrio_id"].to_numpy()}, geometry=ind._punto(S).to_numpy(), crs=ind.CRS_M)
    partes = []
    for rail, buf in ((False, ind.BUFFER_BUS), (True, ind.BUFFER_RAIL)):
        g = puntos.assign(geometry=puntos.buffer(buf))
        u = paradas.loc[paradas["modo"].isin(FERROCARRIL) == rail, ["fuente", "stop_id", "geometry"]].drop_duplicates(["fuente", "stop_id"])
        partes.append(gpd.sjoin(u, g, predicate="within")[["fuente", "stop_id", "barrio_id"]])
    a_pie = pd.concat(partes, ignore_index=True)
    cerca = a_pie.merge(paradas.drop(columns="geometry"), on=["fuente", "stop_id"])

    zonas: dict[str, dict] = {str(z): {} for z in sorted(zona.unique())}
    # Salidas por hora de cada modo: media ponderada por población
    s = cerca.groupby(["modo", "barrio_id"])["salidas_hora"].sum()
    for modo in s.index.get_level_values(0).unique():
        v = s[modo].reindex(peso.index).fillna(0)
        media = (v * peso).groupby(zona.reindex(peso.index)).sum() / peso.groupby(zona.reindex(peso.index)).sum()
        for z, x in media.items():
            if x >= 0.05:
                zonas[z].setdefault("salidas", {})[modo] = round(float(x), 1)
    # Líneas
    cob = _cobertura(cerca, ["modo", "linea"], peso, zona)
    cob = cob[cob >= COBERTURA_LINEA].rename("c").reset_index().sort_values(["c", "linea"], ascending=[False, True])
    for (z, modo), g in cob.groupby(["z", "modo"], sort=False):
        zonas[z].setdefault("lineas", {})[modo] = g["linea"].head(MAX_LINEAS).tolist()
        if len(g) > MAX_LINEAS:
            zonas[z].setdefault("mas", {})[modo] = int(len(g) - MAX_LINEAS)
    # Estaciones y parte de los vecinos con tren o metro a pie
    rail = cerca[cerca["modo"].isin(FERROCARRIL)].copy()
    if len(rail):
        rail["estacion"] = rail["stop_name"].map(_nombre_estacion)
        for z, x in _cobertura(rail.assign(k=1), ["k"], peso, zona).droplevel(1).items():
            zonas[z]["tren_a_pie"] = round(float(x) * 100)
        est = _cobertura(rail, ["estacion", "modo"], peso, zona)
        est = est[est >= COBERTURA_LINEA].rename("c").reset_index().sort_values(["c", "estacion"], ascending=[False, True])
        for z, g in est.groupby("z", sort=False):
            zonas[z]["estaciones"] = g[["estacion", "modo"]].head(MAX_ESTACIONES).to_numpy().tolist()
    # Conexiones directas: la más rápida de cada sección a cada nodo
    directos = [d for d in directos if len(d)]
    if directos:
        d = a_pie.merge(pd.concat(directos, ignore_index=True), on=["fuente", "stop_id"])
        d = d.sort_values("min").drop_duplicates(["barrio_id", "nodo"])
        d["z"], d["w"] = d["barrio_id"].map(zona), d["barrio_id"].map(peso)
        cob = _cobertura(d, ["nodo"], peso, zona)
        for z, g in d.groupby("z"):
            filas = []
            for nodo, n in g.groupby("nodo"):
                if cob[(z, nodo)] < COBERTURA_DIRECTO:
                    continue
                linea, modo = n.groupby(["linea", "modo"])["w"].sum().idxmax()
                filas.append([nodo, linea, modo, max(1, int(round(np.average(n["min"], weights=n["w"]))))])
            if filas:
                zonas[z]["directo"] = sorted(filas, key=lambda f: f[3])[:MAX_DIRECTOS]
    # Colores oficiales de las líneas de tren y metro
    col = paradas[paradas["modo"].isin(FERROCARRIL)].dropna(subset=["route_color"])
    colores = {modo: {ln: f"#{str(c).lstrip('#')}" for ln, c in zip(g["linea"], g["route_color"])}
               for modo, g in col.drop_duplicates(["modo", "linea"]).groupby("modo")}
    return {"colores": colores, "zonas": zonas}
