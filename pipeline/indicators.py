"""Cálculo de cada indicador por sección censal.

Todas las funciones reciben un GeoDataFrame de zonas en EPSG:25830 (metros) con
las columnas `barrio_id` (aquí, el código de sección), `poblacion` y, si
existen, `punto` (dónde vive la gente: dentro del suelo residencial),
`residencial` (geometría del suelo residencial) y `cumun` (municipio). Devuelven
una Series indexada por `barrio_id`. Si falta una fuente devuelven NaN y lo
explican por consola. build.py agrega después las secciones a barrios y
municipios ponderando por población.
"""

from __future__ import annotations

import re
import zipfile
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd

CRS_M = "EPSG:25830"  # ETRS89 / UTM 30N, la proyección oficial en Madrid


def _nan(barrios: gpd.GeoDataFrame, why: str) -> pd.Series:
    print(f"  ! {why}")
    return pd.Series(np.nan, index=barrios["barrio_id"], dtype=float)


def _punto(zones: gpd.GeoDataFrame) -> gpd.GeoSeries:
    """Punto de referencia de cada zona: el de su suelo residencial o su punto interior."""
    if "punto" in zones.columns:
        return gpd.GeoSeries(zones["punto"].to_numpy(), index=zones.index, crs=zones.crs)
    return zones.geometry.representative_point()


def _find_col(df: pd.DataFrame, *candidates: str) -> str | None:
    norm = {c.lower().strip(): c for c in df.columns}
    for cand in candidates:
        for key, col in norm.items():
            if cand in key:
                return col
    return None


# ---------------------------------------------------------------------------
# Aire: media anual de NO₂ interpolada (IDW) en el centroide de cada barrio
# ---------------------------------------------------------------------------

NO2 = 8  # código de magnitud del NO₂ en los ficheros del Ayuntamiento


def no2_annual_by_station(hourly_csv: Path, months: int = 12) -> pd.Series:
    """Media de los últimos `months` meses de NO₂ por estación, solo datos validados.

    Formato del Ayuntamiento: una fila por estación, magnitud y día, con columnas
    H01..H24 (valor) y V01..V24 (validación, "V" = válido).
    """
    frames = []
    for path in ([hourly_csv] if isinstance(hourly_csv, Path) else hourly_csv):
        d = read_csv_any(path, sep=";", dtype=str, low_memory=False)
        d.columns = [c.upper().strip() for c in d.columns]
        frames.append(d)
    df = pd.concat(frames, ignore_index=True)
    df = df[pd.to_numeric(df["MAGNITUD"], errors="coerce") == NO2].copy()
    df["FECHA"] = pd.to_datetime(dict(year=pd.to_numeric(df["ANO"]), month=pd.to_numeric(df["MES"]),
                                      day=pd.to_numeric(df["DIA"])), errors="coerce")
    end = df["FECHA"].max()
    df = df[df["FECHA"] > end - pd.DateOffset(months=months)]
    hours = [f"{h:02d}" for h in range(1, 25)]
    # La Comunidad escribe los decimales con coma ("0,2"); el Ayuntamiento, con punto
    vals = df[[f"H{h}" for h in hours]].apply(
        lambda c: pd.to_numeric(c.str.replace(",", ".", regex=False), errors="coerce")).to_numpy(dtype=float, copy=True)
    valid = df[[f"V{h}" for h in hours]].apply(lambda c: c.str.strip()).to_numpy() == "V"
    vals[~valid] = np.nan
    station = df["PUNTO_MUESTREO"].astype(str).str[:8] if "PUNTO_MUESTREO" in df else (
        df["PROVINCIA"].astype(str).str.zfill(2) + df["MUNICIPIO"].astype(str).str.zfill(3)
        + df["ESTACION"].astype(str).str.zfill(3))
    long = pd.DataFrame({"estacion": station.to_numpy().repeat(24), "v": vals.ravel()})
    return long.groupby("estacion")["v"].mean()


def read_csv_any(path: Path, **kw) -> pd.DataFrame:
    """Lee un CSV probando UTF-8 y, si falla, Latin-1 (los portales usan ambos)."""
    try:
        return pd.read_csv(path, encoding="utf-8-sig", **kw)
    except UnicodeDecodeError:
        return pd.read_csv(path, encoding="latin-1", **kw)


def parse_coord(value) -> float:
    """Convierte 40.41 o 3°42'43.91"O (grados, minutos, segundos) a grados decimales."""
    if isinstance(value, (int, float)):
        return float(value)
    s = str(value).strip().replace(",", ".")
    try:
        return float(s)
    except ValueError:
        pass
    m = re.match(r"""\s*(-?\d+(?:\.\d+)?)\D+(\d+(?:\.\d+)?)\D+(\d+(?:\.\d+)?)[^\dNSEOW]*([NSEOW])?""", s, re.I)
    if not m:
        raise ValueError(f"Coordenada no reconocida: {value!r}")
    deg, mins, secs, hemi = m.groups()
    dec = abs(float(deg)) + float(mins) / 60 + float(secs) / 3600
    if (hemi and hemi.upper() in "SOW") or str(deg).startswith("-"):
        dec = -dec
    return dec


def load_stations(stations_csv: Path) -> gpd.GeoDataFrame:
    df = read_csv_any(stations_csv, sep=None, engine="python")
    code = _find_col(df, "codigo_corto", "codigo", "código")
    lon = _find_col(df, "longitud", "lon")
    lat = _find_col(df, "latitud", "lat")
    if not all([code, lon, lat]):
        raise ValueError(f"No reconozco las columnas de estaciones: {list(df.columns)}")
    df["estacion"] = df[code].astype(str).str.split(".").str[0].str.replace(r"\D", "", regex=True)
    # El código corto (p. ej. 4) se convierte al largo 28079004
    df["estacion"] = df["estacion"].apply(lambda s: s if len(s) >= 8 else f"28079{int(s):03d}")
    pts = gpd.GeoDataFrame(df, geometry=gpd.points_from_xy(df[lon].map(parse_coord), df[lat].map(parse_coord)),
                           crs="EPSG:4326")
    return pts.to_crs(CRS_M)


def idw(targets: gpd.GeoSeries, stations: gpd.GeoDataFrame, values: pd.Series,
        power: float = 2.0) -> tuple[np.ndarray, np.ndarray]:
    """Interpolación por distancia inversa. Devuelve (valor, distancia a la estación más cercana)."""
    st = stations.set_index("estacion").join(values.rename("v"), how="inner").dropna(subset=["v"])
    sx, sy, sv = st.geometry.x.to_numpy(), st.geometry.y.to_numpy(), st["v"].to_numpy()
    tx, ty = targets.x.to_numpy()[:, None], targets.y.to_numpy()[:, None]
    d = np.hypot(tx - sx, ty - sy)
    d = np.maximum(d, 1.0)  # evita dividir por 0 si un centroide cae sobre una estación
    w = 1 / d ** power
    return (w * sv).sum(axis=1) / w.sum(axis=1), d.min(axis=1)


def aire(barrios: gpd.GeoDataFrame, raw: Path) -> tuple[pd.Series, pd.Series]:
    """NO₂ medio de los últimos 12 meses, interpolado entre las estaciones del
    Ayuntamiento (aire_*) y de la Red de la Comunidad (aire_cam_*)."""
    means, stations = [], []
    for horario, estaciones in (("aire_horario", "aire_estaciones"), ("aire_cam_horario", "aire_cam_estaciones")):
        hourly = sorted((raw / horario).glob("*.csv"))
        st_csv = next((raw / estaciones).glob("*.csv"), None)
        if not hourly or not st_csv:
            print(f"  ! Aire: faltan {horario} o {estaciones}")
            continue
        m = no2_annual_by_station(hourly)
        means.append(m)
        stations.append(load_stations(st_csv)[["estacion", "geometry"]])
        print(f"  · {horario}: NO₂ de {m.notna().sum()} estaciones")
    if not means:
        s = _nan(barrios, "Aire: no hay datos de ninguna red")
        return s, s.copy()
    st = pd.concat(stations, ignore_index=True).drop_duplicates("estacion")
    st = gpd.GeoDataFrame(st, geometry="geometry", crs=CRS_M)
    means = pd.concat(means)
    means = means[~means.index.duplicated()]
    val, dist = idw(_punto(barrios), st, means)
    idx = barrios["barrio_id"]
    return pd.Series(val, index=idx), pd.Series(dist, index=idx)


# ---------------------------------------------------------------------------
# Ruido: % de superficie con Lden ≥ 65 dB
# ---------------------------------------------------------------------------

def ruido(barrios: gpd.GeoDataFrame, raw: Path, umbral: float = 65.0) -> pd.Series:
    """% del suelo residencial (o de la zona) con Lden ≥ 65 dB.

    En la capital se usa el ráster del Mapa Estratégico de Ruido 2021 del
    Ayuntamiento. En el resto de municipios, los mapas estratégicos que publica
    el MITECO de grandes carreteras, ferrocarriles y aeropuertos (el de aglomeraciones
    no se usa porque solo cubre algunas ciudades):
    fuera de ellos solo se cartografía el ruido de esas grandes fuentes.
    """
    zonas_geo = barrios
    if "residencial" in barrios.columns:
        zonas_geo = barrios.set_geometry(gpd.GeoSeries(barrios["residencial"].to_numpy(), index=barrios.index,
                                                       crs=barrios.crs))
    capital = (barrios["cumun"] == "28079").to_numpy() if "cumun" in barrios.columns else np.ones(len(barrios), bool)
    out = pd.Series(np.nan, index=barrios["barrio_id"].to_numpy())
    if capital.any():
        out.loc[barrios["barrio_id"].to_numpy()[capital]] = _ruido_raster(zonas_geo[capital], raw, umbral).to_numpy()
    if (~capital).any():
        out.loc[barrios["barrio_id"].to_numpy()[~capital]] = _ruido_mer_mitecco(zonas_geo[~capital], raw, umbral).to_numpy()
    return out


def autovias_sin_mapa(external: Path) -> pd.Series:
    """Municipio (m + código INE) → autovías que faltan en el mapa del MITECO ("A-6, AP-6").

    La lista la genera scripts/build_ruido_incompleto.py. Sin el fichero, no falta ninguna."""
    tabla = external / "ruido_incompleto.csv"
    if not tabla.exists():
        return pd.Series(dtype=object)
    return pd.read_csv(tabla, dtype=str).set_index("barrio_id")["vias"]


def _db_inferior(v) -> float:
    """'65-70', '>75', '65 - 69', 70 → límite inferior del rango en dB."""
    m = re.search(r"(\d+(?:[.,]\d+)?)", str(v))
    return float(m.group(1).replace(",", ".")) if m else np.nan


def _ruido_mer_mitecco(zones: gpd.GeoDataFrame, raw: Path, umbral: float) -> pd.Series:
    shps = sorted(p for d in raw.glob("ruido_mer*") for ext in ("*.shp", "*.geojson") for p in d.rglob(ext))
    # Preparado a mano con pipeline/prepare_ruido_mer.py (los ZIP del MITECO no se pueden bajar con un script)
    preparado = raw.parent / "external" / "ruido_mer_cm.geojson"
    if preparado.exists():
        shps.append(preparado)
    if not shps:
        return _nan(zones, "Ruido: faltan los mapas estratégicos del MITECO (ruido_mer)")
    bbox = tuple(zones.total_bounds)
    capas = []
    for shp in shps:
        try:
            g = gpd.read_file(shp, bbox=tuple(gpd.GeoSeries.from_xy([bbox[0], bbox[2]], [bbox[1], bbox[3]], crs=CRS_M)
                              .to_crs(gpd.read_file(shp, rows=1).crs).total_bounds))
        except Exception as exc:
            print(f"  ! {shp.name}: {exc}")
            continue
        if g.empty:
            continue
        g = g[g.geometry.notna()]
        tipos = g.geom_type.value_counts().to_dict()
        if not any("Polygon" in t for t in tipos):
            print(f"  ! {shp.parent.name}/{shp.name}: sin polígonos ({tipos}); columnas {list(g.columns)}")
            continue
        g = g[g.geom_type.str.contains("Polygon")]
        cand = [c for c in g.columns if c != "geometry" and re.search(r"db|rango|range|gridcode|nivel|isof|lden|valor|class",
                                                                       c, re.I)]
        col = next((c for c in cand if g[c].map(_db_inferior).between(30, 90).mean() > 0.8), None)
        if col is None:
            print(f"  ! {shp.parent.name}/{shp.name}: no encuentro la columna de dB en {list(g.columns)}")
            continue
        g = g[g[col].map(_db_inferior) >= umbral].to_crs(CRS_M)
        print(f"  · {shp.parent.name}/{shp.name}: {len(g)} polígonos ≥ {umbral:.0f} dB (columna {col})")
        if len(g):
            capas.append(g[["geometry"]])
    if not capas:
        return _nan(zones, "Ruido: ningún mapa del MITECO utilizable")
    ruidoso = gpd.GeoDataFrame(geometry=[pd.concat(capas).buffer(0).union_all()], crs=CRS_M)
    z = zones[["barrio_id", "geometry"]].copy()
    inter = gpd.overlay(z, ruidoso, how="intersection", keep_geom_type=True)
    area = inter.set_index("barrio_id").area.groupby(level=0).sum().reindex(z["barrio_id"]).fillna(0)
    # Fuera de los mapas no hay grandes fuentes de ruido: cuenta como 0 %
    return (area / z.set_index("barrio_id").area * 100).clip(0, 100)


def _ruido_raster(barrios: gpd.GeoDataFrame, raw: Path, umbral: float) -> pd.Series:
    from rasterstats import zonal_stats
    import rasterio

    tifs = sorted(p for p in (raw / "ruido").rglob("*.tif") if "lden" in p.name.lower())
    if not tifs:
        return _nan(barrios, "Ruido: no encuentro el ráster Lden dentro de MER2021.zip")
    tif = tifs[0]
    with rasterio.open(tif) as src:
        crs = src.crs
        nodata = src.nodata
    zones = barrios.to_crs(crs)

    def share_above(arr):
        data = arr.compressed() if hasattr(arr, "compressed") else arr
        if nodata is not None:
            data = data[data != nodata]
        # Las celdas sin ruido modelado (fuera de calles) cuentan como < umbral
        return float((data >= umbral).mean() * 100) if data.size else np.nan

    stats = zonal_stats(zones, str(tif), stats=["max"], add_stats={"pct": share_above}, all_touched=False)
    if stats and max((s["max"] or 0) for s in stats) < 30:
        print(f"  ! Ruido: los valores de {tif.name} no parecen dB (máx < 30); revisar la leyenda")
    return pd.Series([s["pct"] for s in stats], index=barrios["barrio_id"])


# ---------------------------------------------------------------------------
# Transporte: salidas por hora en hora punta (7-9 h) de las paradas a pie de casa
# ---------------------------------------------------------------------------

BUFFER_BUS = 500   # m
BUFFER_RAIL = 800  # m (metro, cercanías, tranvía)


def _read_gtfs(zip_path: Path, name: str, **kw) -> pd.DataFrame:
    with zipfile.ZipFile(zip_path) as z:
        member = next((m for m in z.namelist() if m.endswith(name)), None)
        if member is None:
            raise FileNotFoundError(f"{name} no está en {zip_path.name}")
        with z.open(member) as f:
            return pd.read_csv(f, dtype=str, **kw)


def _service_day(zip_path: Path) -> tuple[str, set[str]]:
    """Elige un martes típico y devuelve (fecha, service_ids).

    Un martes típico es el que tiene la combinación de servicios que más se
    repite entre todos los martes del calendario. No vale "el martes con más
    servicios": cuando un operador publica el horario nuevo antes de que caduque
    el viejo, el día en que se solapan tiene los dos activos y las salidas salen
    duplicadas (la EMT, el 1/12/2026, multiplicó por 10 el indicador).
    Si dos combinaciones empatan, gana la que tiene más servicios y luego la más
    reciente.
    """
    services: dict[str, set[str]] = {}
    try:
        cal = _read_gtfs(zip_path, "calendar.txt")
        for _, r in cal.iterrows():
            if r.get("tuesday") == "1":
                for day in pd.date_range(r["start_date"], r["end_date"], freq="W-TUE"):
                    services.setdefault(day.strftime("%Y%m%d"), set()).add(r["service_id"])
    except FileNotFoundError:
        pass
    try:
        cd = _read_gtfs(zip_path, "calendar_dates.txt")
        for _, r in cd.iterrows():
            d = pd.Timestamp(r["date"])
            if d.dayofweek != 1:
                continue
            s = services.setdefault(r["date"], set())
            (s.add if r["exception_type"] == "1" else s.discard)(r["service_id"])
    except FileNotFoundError:
        pass
    services = {d: s for d, s in services.items() if s}
    if not services:
        raise ValueError(f"{zip_path.name}: sin calendario utilizable")
    by_set: dict[frozenset, list[str]] = {}
    for d in sorted(services):
        by_set.setdefault(frozenset(services[d]), []).append(d)
    best = max(by_set, key=lambda k: (len(by_set[k]), len(k), by_set[k][-1]))
    # De esos martes, el primero a partir de hoy (o el último si ya pasaron todos)
    today = pd.Timestamp.today().strftime("%Y%m%d")
    day = next((d for d in by_set[best] if d >= today), by_set[best][-1])
    return day, set(best)


def _secs(t: pd.Series) -> pd.Series:
    """'25:10:00' → segundos desde medianoche (GTFS permite horas > 24)."""
    if t.empty:
        return pd.Series(dtype="int64", index=t.index)
    parts = t.str.strip().str.split(":", expand=True).astype(int)
    return parts[0] * 3600 + parts[1] * 60 + parts[2]


def _informative_frequencies(freq: pd.DataFrame, st: pd.DataFrame) -> set[str]:
    """Viajes que tienen fila en frequencies.txt pero son viajes reales con horario.

    En un viaje por frecuencia de verdad (metro), stop_times es una plantilla
    que suele empezar a las 00:00 y el viaje tiene varias franjas. La EMT, desde
    diciembre de 2026, publica cada viaje real con su hora de salida y le añade
    una única fila de frecuencia con el intervalo de esa franja, solo como dato.
    Si se expandieran, cada viaje contaría como decenas de salidas (el indicador
    de transporte se multiplicó por 10). Se tratan como horario fijo los viajes
    con una sola franja cuya primera salida cae dentro de esa franja.
    """
    if freq.empty:
        return set()
    one = freq[~freq["trip_id"].duplicated(keep=False)]
    first = (st[st["trip_id"].isin(one["trip_id"])]
             .assign(s=lambda d: _secs(d["departure_time"]))
             .groupby("trip_id")["s"].min())
    one = one.assign(a=_secs(one["start_time"]).values, b=_secs(one["end_time"]).values,
                     first=one["trip_id"].map(first).values)
    inside = one[(one["first"] > 0) & (one["first"] >= one["a"]) & (one["first"] <= one["b"])]
    return set(inside["trip_id"])


# El GTFS de Metro que publica el CRTM trae la línea 3 en routes.txt y sus andenes en stops.txt,
# pero ningún viaje: sin ella, Sol, Lavapiés o Villaverde salían peor conectados de lo que están.
# Se reconstruye con sus estaciones en orden y valores prudentes: un tren cada 4 min en hora
# punta (como las líneas 1, 4 y 6 en ese mismo GTFS) y 2 min entre estaciones.
LINEA_3 = ["MONCLOA", "ARGUELLES", "VENTURA RODRIGUEZ", "PLAZA DE ESPAÑA", "CALLAO", "SOL", "LAVAPIES", "EMBAJADORES",
           "PALOS DE LA FRONTERA", "DELICIAS", "LEGAZPI", "ALMENDRALES", "HOSPITAL 12 DE OCTUBRE", "SAN FERMIN-ORCASUR",
           "CIUDAD DE LOS ANGELES", "VILLAVERDE BAJO CRUCE", "SAN CRISTOBAL", "VILLAVERDE ALTO", "EL CASAR"]
LINEA_3_ID, LINEA_3_INTERVALO, LINEA_3_ENTRE_ESTACIONES = "4__3___", 240, 120  # segundos


def _sin_tildes(x) -> str:
    import unicodedata
    return "".join(c for c in unicodedata.normalize("NFD", str(x).upper().replace("Ñ", "\0")) if not unicodedata.combining(c)).replace("\0", "Ñ")


def _completar_linea_3(zip_path: Path, routes, trips, st, freq):
    """Añade los viajes de la línea 3 si el GTFS de Metro la declara y no trae ninguno."""
    if LINEA_3_ID not in set(routes["route_id"]) or LINEA_3_ID in set(trips["route_id"]):
        return trips, st, freq
    stops = _read_gtfs(zip_path, "stops.txt", usecols=["stop_id", "stop_name"])
    stops = stops[~stops["stop_id"].str.startswith(("acc_", "est_"))]
    por_nombre = stops.assign(k=stops["stop_name"].map(_sin_tildes)).drop_duplicates("k").set_index("k")["stop_id"]
    ids = [por_nombre.get(n) for n in LINEA_3]
    if None in ids:
        print(f"    ! Línea 3: no encuentro {[n for n, i in zip(LINEA_3, ids) if i is None]}")
        ids = [i for i in ids if i is not None]
    ruta = routes[routes["route_id"] == LINEA_3_ID].iloc[0]
    for sentido, paradas in (("ida", ids), ("vuelta", ids[::-1])):
        t = f"linea3-{sentido}"
        trips = pd.concat([trips, pd.DataFrame([{**ruta, "trip_id": t}])], ignore_index=True)
        segs = [i * LINEA_3_ENTRE_ESTACIONES for i in range(len(paradas))]
        st = pd.concat([st, pd.DataFrame({
            "trip_id": t, "stop_id": paradas, "route_id": LINEA_3_ID, "route_type": ruta["route_type"],
            "departure_time": [f"{x // 3600:02d}:{x // 60 % 60:02d}:{x % 60:02d}" for x in segs]})], ignore_index=True)
        # Dos franjas, como el resto de líneas: es una plantilla, no un viaje con hora propia
        freq = pd.concat([freq, pd.DataFrame([
            {"trip_id": t, "start_time": a, "end_time": b, "headway_secs": str(LINEA_3_INTERVALO)}
            for a, b in (("07:00:00", "08:00:00"), ("08:00:00", "09:00:00"))])], ignore_index=True)
    print(f"    Metro: línea 3 reconstruida con {len(ids)} estaciones (el GTFS no trae sus viajes)")
    return trips, st, freq


def _viajes_activos(zip_path: Path, t0: int, t1: int):
    """Viajes del día típico: (día, viajes con su línea, horarios, frecuencias reales)."""
    day, active = _service_day(zip_path)
    cols = {"route_id", "route_type", "route_short_name", "route_color"}
    routes = _read_gtfs(zip_path, "routes.txt", usecols=lambda c: c.strip() in cols)
    routes = routes.reindex(columns=sorted(cols))
    trips = _read_gtfs(zip_path, "trips.txt", usecols=["route_id", "service_id", "trip_id"])
    trips = trips[trips["service_id"].isin(active)].merge(routes, on="route_id")
    st = _read_gtfs(zip_path, "stop_times.txt", usecols=["trip_id", "stop_id", "departure_time"])
    st = st.merge(trips[["trip_id", "route_id", "route_type"]], on="trip_id")
    try:
        freq = _read_gtfs(zip_path, "frequencies.txt", usecols=["trip_id", "start_time", "end_time", "headway_secs"])
        freq = freq[freq["trip_id"].isin(trips["trip_id"])]
    except (FileNotFoundError, ValueError):
        freq = pd.DataFrame(columns=["trip_id", "start_time", "end_time", "headway_secs"])
    freq = freq[~freq["trip_id"].isin(_informative_frequencies(freq, st))]
    trips, st, freq = _completar_linea_3(zip_path, routes, trips, st, freq)
    return day, active, routes, trips, st, freq


def salidas_por_linea(zip_path: Path, start: str = "07:00:00", end: str = "09:00:00") -> pd.DataFrame:
    """Salidas por hora de cada línea en cada parada, en la franja indicada de un martes típico.

    Tiene en cuenta los dos modos de GTFS: viajes con horario (stop_times) y
    viajes por frecuencia (frequencies.txt, típico de metro y EMT), donde
    stop_times solo es una plantilla y las salidas salen de headway_secs.
    """
    t0, t1 = _secs(pd.Series([start])).iat[0], _secs(pd.Series([end])).iat[0]
    hours = (t1 - t0) / 3600
    day, active, routes, trips, st, freq = _viajes_activos(zip_path, t0, t1)
    clave = ["stop_id", "route_id", "route_type"]

    # 1) Viajes con horario fijo
    fixed = st[~st["trip_id"].isin(freq["trip_id"])]
    secs = _secs(fixed["departure_time"])
    fixed = fixed[(secs >= t0) & (secs < t1)]
    counts = [fixed.groupby(clave).size().rename("n")]

    # 2) Viajes por frecuencia: salidas en la franja = solape / intervalo
    if len(freq):
        f = freq.assign(a=_secs(freq["start_time"]), b=_secs(freq["end_time"]),
                        h=freq["headway_secs"].astype(float))
        f["n"] = (np.minimum(f["b"], t1) - np.maximum(f["a"], t0)).clip(lower=0) / f["h"]
        per_trip = f.groupby("trip_id")["n"].sum()
        tpl = st[st["trip_id"].isin(per_trip.index)].drop_duplicates(["trip_id", "stop_id"])
        tpl = tpl.assign(n=tpl["trip_id"].map(per_trip))
        counts.append(tpl.groupby(clave)["n"].sum())

    total = pd.concat(counts).groupby(level=[0, 1, 2]).sum()
    out = (total / hours).rename("salidas_hora").reset_index()
    out = out[out["salidas_hora"] > 0]
    if out.empty:
        raise ValueError(f"{zip_path.name}: ninguna salida entre {start} y {end} el día {day}")
    cols = ["stop_id", "stop_name", "stop_lat", "stop_lon"]
    stops = _read_gtfs(zip_path, "stops.txt", usecols=lambda c: c.strip() in cols).reindex(columns=cols)
    out = out.merge(stops, on="stop_id").merge(routes.drop(columns="route_type"), on="route_id", how="left")
    out["fuente"] = zip_path.parent.name
    out["dia"] = day
    # Diagnóstico en el log: ayuda a ver de un vistazo si un feed cambia de escala
    por_parada = out.groupby("stop_id")["salidas_hora"].sum()
    print(f"    {zip_path.parent.name}: {len(active)} servicios, {len(trips)} viajes, "
          f"{len(freq)} filas de frecuencia, {len(por_parada)} paradas, {out['route_id'].nunique()} líneas, "
          f"{por_parada.sum():,.0f} salidas/h en total, máx. {por_parada.max():,.0f} en una parada")
    return out


def departures_per_hour(zip_path: Path, start: str = "07:00:00", end: str = "09:00:00") -> pd.DataFrame:
    """Salidas por hora de cada parada (todas las líneas juntas)."""
    out = salidas_por_linea(zip_path, start, end)
    return (out.groupby(["stop_id", "route_type", "stop_lat", "stop_lon", "fuente", "dia"], as_index=False)["salidas_hora"]
            .sum())


def _es_ferrocarril(route_type: pd.Series) -> pd.Series:
    t = route_type.astype(int)
    return t.isin([0, 1, 2, 5, 7, 12]) | (t // 100).isin([1, 4, 9])


def transporte(barrios: gpd.GeoDataFrame, raw: Path) -> pd.Series:
    frames = []
    for d in sorted(raw.glob("gtfs_*")):
        z = next(d.glob("*.zip"), None)
        if not z:
            continue
        try:
            frames.append(departures_per_hour(z))
            print(f"  · {d.name}: día de referencia {frames[-1]['dia'].iat[0]}")
        except Exception as exc:
            print(f"  ! {d.name}: {exc}")
    if not frames:
        return _nan(barrios, "Transporte: no hay ningún GTFS utilizable")
    deps = pd.concat(frames)
    pts = gpd.GeoDataFrame(deps, geometry=gpd.points_from_xy(deps["stop_lon"].astype(float),
                                                            deps["stop_lat"].astype(float)),
                           crs="EPSG:4326").to_crs(CRS_M)
    rail = _es_ferrocarril(pts["route_type"])
    # Salidas por hora en las paradas a pie desde donde vive la gente de cada sección
    result = pd.Series(0.0, index=barrios["barrio_id"])
    punto = gpd.GeoDataFrame({"barrio_id": barrios["barrio_id"].to_numpy()},
                             geometry=_punto(barrios).to_numpy(), crs=CRS_M)
    for subset, buf in ((pts[~rail], BUFFER_BUS), (pts[rail], BUFFER_RAIL)):
        zones = punto.copy()
        zones["geometry"] = zones.buffer(buf)
        j = gpd.sjoin(subset[["salidas_hora", "geometry"]], zones, predicate="within")
        result = result.add(j.groupby("barrio_id")["salidas_hora"].sum(), fill_value=0)
    return result.round(1)


# ---------------------------------------------------------------------------
# Zonas verdes: % de verde (parques, bosque y monte) a menos de 1 km de casa
# ---------------------------------------------------------------------------

RADIO_VERDE = 1000  # m, el mismo paseo que en servicios


def verde(barrios: gpd.GeoDataFrame, raw: Path, radio: int = RADIO_VERDE) -> pd.Series:
    """Parte del entorno de casa (círculo de 1 km) que es parque, bosque o monte.

    Se mide sobre superficie y no por habitante: dividir entre los vecinos
    premiaba a los sitios con poca gente (El Pardo) y dejaba sin verde a los
    pueblos rodeados de pinar, porque el monte no está cartografiado como parque.
    """
    capas = [p for c in ("verde", "naturaleza") if (p := raw / "osm" / f"{c}.geojson").exists()]
    if not capas:
        return _nan(barrios, "Verde: falta data/raw/osm/verde.geojson (ejecuta pipeline/osm.py)")
    geoms = pd.concat([gpd.read_file(p).to_crs(CRS_M).geometry for p in capas])
    # Unidos para no contar dos veces un pinar que está dentro de un parque
    unido = gpd.GeoSeries(geoms.simplify(5).buffer(0).to_numpy(), crs=CRS_M).union_all()
    parks = gpd.GeoDataFrame(geometry=gpd.GeoSeries([unido], crs=CRS_M).explode(ignore_index=True), crs=CRS_M)
    zones = gpd.GeoDataFrame({"barrio_id": barrios["barrio_id"].to_numpy()},
                             geometry=_punto(barrios).buffer(radio).to_numpy(), crs=CRS_M)
    circulo = zones.set_index("barrio_id").area
    inter = gpd.overlay(zones, parks, how="intersection")
    area = inter.assign(a=inter.area).groupby("barrio_id")["a"].sum().reindex(barrios["barrio_id"]).fillna(0)
    return (area / circulo * 100).round(1)


# ---------------------------------------------------------------------------
# Ocio y servicios: categorías a pie de casa (cada una se normaliza por separado)
# ---------------------------------------------------------------------------

# El día a día y el ocio cuentan la mitad cada uno en la nota (ver build.py)
DIA_A_DIA = ["supermercados", "farmacias", "centros_salud", "colegios", "guarderias", "mercados"]
OCIO = ["restaurantes", "bares_cafes", "cultura", "deporte", "centros_comerciales"]
SERVICIOS = DIA_A_DIA + OCIO
RADIO_SERVICIOS = 1000  # m, unos 12-15 minutos andando
# A un centro comercial se va más lejos: con 1 km casi nadie tendría uno
RADIO_PROPIO = {"centros_comerciales": 3000}


def servicios_por_categoria(barrios: gpd.GeoDataFrame, raw: Path) -> pd.DataFrame:
    """Número de sitios de cada categoría a menos de 1 km (o su radio propio) de donde vive la gente."""
    idx = barrios["barrio_id"]
    out = {}
    for cat in SERVICIOS:
        path = raw / "osm" / f"{cat}.geojson"
        if not path.exists():
            print(f"  ! Servicios: falta {path.name}")
            continue
        zonas = gpd.GeoDataFrame({"barrio_id": idx.to_numpy()}, crs=CRS_M,
                                 geometry=_punto(barrios).buffer(RADIO_PROPIO.get(cat, RADIO_SERVICIOS)).to_numpy())
        pts = gpd.read_file(path).to_crs(CRS_M)
        j = gpd.sjoin(pts, zonas, predicate="within")
        n = j.groupby("barrio_id").size().reindex(idx).fillna(0)
        if n.sum() == 0:
            print(f"  ! Servicios: {cat} no tiene ningún elemento; se omite")
            continue
        out[cat] = n.astype(float)
    return pd.DataFrame(out, index=idx)


# ---------------------------------------------------------------------------
# Alquiler: mediana €/m²·mes (SERPAVI) de sección censal a barrio
# ---------------------------------------------------------------------------

def alquiler(barrios: gpd.GeoDataFrame, raw: Path) -> pd.Series:
    """Mediana del alquiler (€/m²·mes) del SERPAVI en cada sección censal.

    Lee data/external/serpavi_cm_secciones.csv (pipeline/prepare_serpavi.py). Una
    sección sin dato (pocos contratos) toma el valor de su municipio
    (serpavi_cm_municipios.csv), si lo hay.
    """
    external = raw.parent / "external"
    tabla = external / "serpavi_cm_secciones.csv"
    if not tabla.exists():
        return _nan(barrios, "Alquiler: falta data/external/serpavi_cm_secciones.csv (ejecuta pipeline/prepare_serpavi.py)")
    df = pd.read_csv(tabla, dtype={"cusec": str})
    df["cusec"] = df["cusec"].str.zfill(10)
    val = df.set_index("cusec")["mediana_eur_m2"].reindex(barrios["barrio_id"])
    mun_path = external / "serpavi_cm_municipios.csv"
    if mun_path.exists():
        mun = pd.read_csv(mun_path, dtype={"cumun": str}).set_index("cumun")["mediana_eur_m2"]
        cumun = pd.Series(barrios["barrio_id"].str[:5].to_numpy(), index=barrios["barrio_id"].to_numpy())
        antes = val.isna().sum()
        val = val.fillna(cumun.map(mun))
        print(f"  · {antes - val.isna().sum()} secciones sin dato propio toman el de su municipio")
    print(f"  · Alquiler (año {int(df['anio'].max())}) en {val.notna().sum()} de {len(val)} secciones")
    return val.round(2)
